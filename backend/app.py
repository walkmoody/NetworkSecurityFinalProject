"""HTTP layer between the React frontend and the Quiz Agent.

Run from repository root: uvicorn backend.app:app --host 127.0.0.1 --port 8000
Set QUIZ_LLM=mock to run without Ollama. Quizzes always use the rag_pipeline ChromaDB knowledge base.
Every endpoint except /api/auth/* requires a signed-in session (see backend/auth.py).
"""

import logging
import os
from threading import Lock
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request, Response, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend import auth
from backend.tracing import TracedQuizAgent, step, stream
from llm import MockLLM, OllamaClient
from llm.contracts import ModelError
from quizAgent.errors import AccessDenied, AttemptConflict, QuizError, ValidationError
from quizAgent.mock_backend import MockBackend
from quizAgent.web_citations import add_web_citations
from rag_pipeline.embeddings import get_collection
from tutorAgent import TutorAgent, TutorError
from tutorAgent.course_profile import get_profile

SESSION_COOKIE = "tutor_session"
# The API is only for this machine. Accepting only these Host and Origin values blocks DNS
# rebinding and cross-site requests from other websites open in the same browser.
LOCAL_HOSTS = ["127.0.0.1", "localhost", "::1", "[::1]"]

log = logging.getLogger("backend")
use_mock = os.environ.get("QUIZ_LLM", "ollama").lower() == "mock"
model = MockLLM() if use_mock else OllamaClient()



def list_courses() -> list[str]:
    """Course folders in data/ that rag_pipeline.build_index has indexed."""
    metadatas = get_collection().get(include=["metadatas"])["metadatas"]
    return sorted({m["course"] for m in metadatas if m.get("course")})


# Reports each rag_pipeline, model, and agent call while a request runs (see backend/tracing.py).
agent = TracedQuizAgent(model)

# Login sessions (backend/auth.py). Each one gets its own MockBackend, so quiz attempts stay
# isolated per sign-in. The user ID inside each backend is fixed server-side, never taken from the client.
sessions = auth.SessionStore()
throttle = auth.LoginThrottle()
_backend_lock = Lock()

app = FastAPI(title="Network Security Tutor API", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)


def _is_local_origin(origin: str) -> bool:
    try:
        return urlsplit(origin).scheme in ("http", "https") and urlsplit(origin).hostname in LOCAL_HOSTS
    except ValueError:
        return False


@app.middleware("http")
async def local_only_and_headers(request: Request, call_next):
    # Browsers send Origin on cross-site POSTs. Refuse any that didn't come from a local page
    # (CSRF defense on top of the SameSite=Strict cookie).
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin and not _is_local_origin(origin):
        return JSONResponse({"detail": "Cross-site requests are not allowed."}, status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def require_session(request: Request) -> auth.Session:
    session = sessions.get(request.cookies.get(SESSION_COOKIE))
    if session is None:
        raise HTTPException(status_code=401, detail="Please sign in.")
    return session


def _backend(session: auth.Session) -> MockBackend:
    with _backend_lock:
        if "quiz" not in session.state:
            # A session may use every course indexed when it starts; sign in again to pick up new courses.
            session.state["quiz"] = MockBackend(agent, {"student": tuple(list_courses())})
        return session.state["quiz"]


def _error(exc: Exception) -> tuple[int, str]:
    """Status and user-safe message for an error, shared by JSON and streamed responses."""
    if isinstance(exc, ValidationError):
        return 400, str(exc)
    if isinstance(exc, AttemptConflict):
        return 409, str(exc)
    if isinstance(exc, AccessDenied):
        return 403, str(exc)
    if isinstance(exc, QuizError):  # EvidenceUnavailable and other quiz workflow failures
        return 422, str(exc)
    if isinstance(exc, ModelError):
        log.warning("Model error: %s", exc)
        return 502, "The local model is unavailable or returned an invalid response."
    log.error("Unexpected error", exc_info=exc)
    return 500, "Unexpected server error."


def _error_response(_, exc):
    status, detail = _error(exc)
    return JSONResponse({"detail": detail}, status_code=status)


for _exc_type in (QuizError, ModelError, Exception):
    app.add_exception_handler(_exc_type, _error_response)


@app.exception_handler(RequestValidationError)
def _validation_error(_, exc: RequestValidationError):
    # FastAPI's default 422 body echoes the submitted values, which would include passwords.
    errors = [{"loc": e.get("loc"), "msg": e.get("msg")} for e in exc.errors()]
    return JSONResponse({"detail": errors}, status_code=422)


def _streamed(work):
    """Stream progress steps, then the result."""
    return stream(work, _error)


class Credentials(BaseModel):
    username: str
    password: str


def _start_session(response: Response, record: dict) -> dict:
    token = sessions.create(record)
    # HttpOnly: page scripts can't read the token. SameSite=Strict: other sites can't send it.
    # Path=/api: only API calls carry it. No Max-Age: the cookie ends with the browser session.
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="strict", path="/api")
    return {"configured": True, "authenticated": True, "username": record["username"]}


@app.get("/api/auth/status")
def auth_status(request: Request):
    session = sessions.get(request.cookies.get(SESSION_COOKIE))
    return {"configured": auth.is_configured(), "authenticated": session is not None,
            "username": session.username if session else None}


@app.post("/api/auth/setup", status_code=201)
def auth_setup(body: Credentials, request: Request, response: Response):
    """First run only: create the single account and sign in."""
    try:
        record = auth.create_account(body.username, body.password)
    except auth.AccountExists as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    sessions.delete(request.cookies.get(SESSION_COOKIE))
    log.info("Account created for the local user.")
    return _start_session(response, record)


@app.post("/api/auth/login")
def auth_login(body: Credentials, request: Request, response: Response):
    if not auth.is_configured():
        raise HTTPException(status_code=409, detail="No account exists yet. Create one first.")
    # One check at a time, so parallel requests can't slip past the failure counter.
    with throttle.lock:
        try:
            throttle.check()
        except auth.LockedOut as exc:
            raise HTTPException(status_code=429, detail=str(exc),
                                headers={"Retry-After": str(exc.retry_after)}) from exc
        record = auth.verify_login(body.username, body.password)
        if record is None:
            throttle.failed()
            log.warning("Failed sign-in attempt.")
            raise HTTPException(status_code=401, detail="Incorrect username or password.")
        throttle.succeeded()
    # A new token on every sign-in prevents session fixation.
    sessions.delete(request.cookies.get(SESSION_COOKIE))
    return _start_session(response, record)


@app.post("/api/auth/logout", status_code=204)
def auth_logout(request: Request, response: Response):
    sessions.delete(request.cookies.get(SESSION_COOKIE))
    response.delete_cookie(SESSION_COOKIE, path="/api", httponly=True, samesite="strict")


class CreateQuizBody(BaseModel):
    course_id: str
    mode: str
    topic_id: str | None = None
    question_counts: dict[str, int]


class SubmitBody(BaseModel):
    answers: dict[str, str | bool]
    # Opt-in: add a Wikipedia further-reading link to each question's feedback (scores unaffected).
    internet_assisted: bool = False


class RetryBody(BaseModel):
    internet_assisted: bool = False


def _with_web_citations(backend: MockBackend, attempt_id: str, result: dict) -> dict:
    """Add internet citations after grading. Question texts come from the server's copy."""
    quiz = backend.get_quiz("student", attempt_id)
    with step("tutorAgent.web_lookup — Wikipedia further reading (sends only keywords from each question)") as s:
        try:
            linked, added = add_web_citations(result, quiz["questions"], quiz["course_id"])
        except Exception:
            # The grade is already saved; a lookup problem must never hide it.
            log.warning("Internet citation lookup failed after grading", exc_info=True)
            s.result = "unavailable; showing course citations only"
            return result
        s.result = f"{added} of {len(quiz['questions'])} questions linked"
    return linked


@app.get("/api/health")
def health(_: auth.Session = Depends(require_session)):
    return {"mode": "mock"} if use_mock else model.check_connection()


@app.get("/api/courses")
def courses(_: auth.Session = Depends(require_session)):
    return {"courses": list_courses()}


@app.get("/api/courses/{course_id}/profile")
def course_profile(course_id: str, _: auth.Session = Depends(require_session)):
    """Display settings for a course: optional course_profiles/<course>.json, else defaults."""
    if course_id not in list_courses():
        raise HTTPException(status_code=403, detail="This course is not in the approved knowledge base.")
    profile = get_profile(course_id)
    return {"course_id": course_id, "subject": profile.subject, "suggestions": list(profile.suggestions)}


# Quiz endpoints stream NDJSON: {"type": "step", ...} lines while the agent works, then one
# {"type": "result", "data": ...} or {"type": "error", "status": ..., "detail": ...} line.
@app.post("/api/quiz")
def create_quiz(body: CreateQuizBody, session: auth.Session = Depends(require_session)):
    backend = _backend(session)

    def work():
        with step("MockBackend.create_quiz — generating the quiz; answer keys stay on the server"):
            return backend.create_quiz("student", {
                "course_id": body.course_id, "mode": body.mode, "topic_id": body.topic_id,
                "question_counts": body.question_counts,
            })
    return _streamed(work)


@app.post("/api/quiz/{attempt_id}/submit")
def submit_answers(attempt_id: str, body: SubmitBody, session: auth.Session = Depends(require_session)):
    backend = _backend(session)

    def work():
        with step("MockBackend.submit_answers — locking your answers, grading, and attaching citations"):
            result = backend.submit_answers("student", attempt_id, body.answers)
        return _with_web_citations(backend, attempt_id, result) if body.internet_assisted else result
    return _streamed(work)


@app.post("/api/quiz/{attempt_id}/retry")
def retry_grading(attempt_id: str, body: RetryBody | None = None,
                  session: auth.Session = Depends(require_session)):
    backend = _backend(session)
    internet_assisted = bool(body and body.internet_assisted)

    def work():
        with step("MockBackend.retry_grading — grading your locked answers again"):
            result = backend.retry_grading("student", attempt_id)
        return _with_web_citations(backend, attempt_id, result) if internet_assisted else result
    return _streamed(work)


class TutorBody(BaseModel):
    question: str
    course_id: str
    internet_assisted: bool = False


@app.post("/api/tutor/ask")
def ask_tutor(body: TutorBody, _: auth.Session = Depends(require_session)):
    """Use the same runtime and course index as Quiz, without another server."""
    if body.course_id not in list_courses():
        raise HTTPException(status_code=403, detail="This course is not in the approved knowledge base.")
    if use_mock:
        raise HTTPException(status_code=503, detail="Tutor requires an available local Ollama model.")
    from rag_pipeline.retriever import retrieve_documents

    tutor = TutorAgent(
        course_id=body.course_id, llm_client=model,
        retriever=lambda query, top_k: retrieve_documents(
            query, top_k=top_k, course=body.course_id, expand_titles=True
        ),
    )
    try:
        return tutor.ask(body.question, course_id=body.course_id, internet_assisted=body.internet_assisted)
    except TutorError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
