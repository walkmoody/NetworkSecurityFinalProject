"""Opt-in Wikipedia citation lookup. Course documents never leave the host."""
import json
import re
from urllib.parse import urlencode, quote
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

from .course_profile import get_profile


class WebLookupUnavailable(RuntimeError):
    pass


class WebLookupFailed(WebLookupUnavailable):
    """Wikipedia could not be reached or answered badly (as opposed to: no matching article)."""


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise WebLookupFailed("Public citation service redirected the request.")

API = "https://en.wikipedia.org/w/api.php"
BASE = "https://en.wikipedia.org/wiki/"

MAX_RESPONSE_BYTES = 400_000  # a whole article's plain text; the largest are about 200 KB


def _fetch(request):
    opener = build_opener(ProxyHandler({}), _NoRedirects())
    with opener.open(request, timeout=8) as response:
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Response too large")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Invalid provider JSON")
    return data

# Words that carry no topic; everything else in the question may be sent as a search keyword.
STOPWORDS = frozenset("""
a about above after again all also an and any are as at be because been before being below
between both but by can could did do does doing during each explain few for from give had has
have how i if in into is it its just me more most my no nor not of off on once only or other our
out over own please same she should so some such tell than that the their them then there these
they this those through to too under until up very was we were what when where which while who
whom why will with would you your example examples difference differences between mean means
meaning describe define definition work works role used use using purpose
statement statements best describes described following true false correct incorrect
primary main likely option options choose select answer supported covered according
lecture lectures slide slides chapter section sections page pages sample material materials
course courses notes say says said
""".split())
MAX_TERMS = 6
MAX_QUERY_CHARS = 80
MIN_SEARCH_SIMILARITY = 0.55  # on-topic hits scored 0.74-0.87 in testing; off-topic ones up to 0.52
HEADERS = {
    "Accept": "application/json",
    "User-Agent": "TutorBot-Prototype/1.0 (educational citation lookup; https://github.com/walkmoody/NetworkSecurityFinalProject)",
}


# File names and paths ("NetworkSecurity/Lecture 4_slides.pdf") can appear in generated quiz
# questions; they name private documents, so they are removed before keywords are picked.
FILE_LIKE = re.compile(r"\S*[/\\_]\S*|\S+\.(?:pdf|txt|docx?|pptx?)\b", re.IGNORECASE)


def search_terms(question: str, course_id: str | None = None) -> str:
    """Keywords from the question only: letters/digits, no stopwords, at most 6.

    The course ID and anything that looks like a file name or path are dropped, so a
    question that mentions them doesn't send them.
    """
    text = FILE_LIKE.sub(" ", question)
    if isinstance(course_id, str) and course_id.strip():
        text = re.sub(re.escape(course_id.strip()), " ", text, flags=re.IGNORECASE)
    words = re.findall(r"[a-z0-9][a-z0-9\-.]*[a-z0-9]|[a-z0-9]", text.lower())
    terms = []
    for word in words:
        if word not in STOPWORDS and len(word) > 1 and not word.isdigit() and word not in terms:
            terms.append(word)
    return " ".join(terms[:MAX_TERMS])[:MAX_QUERY_CHARS].strip()


SEARCH_RESULTS = 5  # candidates ranked locally against the question
MAX_WEB_CHARS = 2800      # text handed to the model, same budget as before
PASSAGE_CHARS = 700       # article paragraphs are grouped into passages about this long


def _best_match(question: str, pages: list[dict], subject: str = "") -> dict | None:
    """The search hit closest to the question, read in the course's subject, if close enough.

    Scoring runs on the local embedding model, so nothing extra is sent anywhere.
    """
    from rag_pipeline.embeddings import load_embedding_model  # loaded once per process
    model = load_embedding_model()
    vectors = model.encode([question + (f" ({subject})" if subject else "")]
                           + [p["extract"][:1000] for p in pages], normalize_embeddings=True)
    scores = [float(vectors[0] @ v) for v in vectors[1:]]
    best = max(range(len(pages)), key=scores.__getitem__)
    return pages[best] if scores[best] >= MIN_SEARCH_SIMILARITY else None


def _passages(text: str) -> list[str]:
    """Group the article's paragraphs into passages of about PASSAGE_CHARS."""
    passages, current = [], ""
    for paragraph in (p.strip() for p in text.split("\n")):
        if not paragraph:
            continue
        if current and len(current) + len(paragraph) > PASSAGE_CHARS:
            passages.append(current)
            current = ""
        current = (current + " " + paragraph).strip()
    if current:
        passages.append(current)
    return passages


def _relevant_text(question: str, article: str) -> str:
    """The article's intro plus the passages closest to the question, in article order.

    An article's intro rarely answers a specific question (the Firewall intro never mentions
    stateful inspection), so the rest of the article is ranked locally with the embedding model.
    """
    article = article.strip()
    if len(article) <= MAX_WEB_CHARS:
        return article
    passages = _passages(article)
    from rag_pipeline.embeddings import load_embedding_model  # loaded once per process
    model = load_embedding_model()
    vectors = model.encode([question] + passages, normalize_embeddings=True)
    ranked = sorted(range(len(passages)), key=lambda i: -float(vectors[0] @ vectors[i + 1]))
    chosen, used = {0}, len(passages[0])  # keep the intro for context
    for i in ranked:
        if i not in chosen and used + len(passages[i]) <= MAX_WEB_CHARS:
            chosen.add(i)
            used += len(passages[i])
    return "\n\n".join(passages[i] for i in sorted(chosen))[:MAX_WEB_CHARS]


def _article_text(title: str) -> str:
    """The whole article as plain text; one request with the article title only."""
    params = {"action": "query", "prop": "extracts", "explaintext": "1",
              "exsectionformat": "plain", "redirects": "1", "format": "json", "titles": title}
    pages = _fetch(Request(API + "?" + urlencode(params), headers=HEADERS))["query"]["pages"]
    if not isinstance(pages, dict) or len(pages) != 1:
        raise ValueError("Invalid encyclopedia pages")
    page = next(iter(pages.values()))
    text = page.get("extract")
    if "missing" in page or not isinstance(text, str) or not text.strip():
        raise ValueError("Missing public article")
    return text




def _find_page(question: str, course_id: str | None) -> tuple[dict, str]:
    """The one article for the question, and exactly what was sent to Wikipedia to find it.

    The article is a curated title from the course profile, else a search. Only that title or
    up to 6 keywords from the question are sent. The course ID, course text, and the profile's
    subject never leave the machine.
    """
    if not isinstance(question, str) or not question.strip():
        raise WebLookupUnavailable("No public topic selected.")
    profile = get_profile(course_id)
    title = profile.curated_article(question)
    # pageprops marks disambiguation pages ("RSA may refer to: ..."), which list unrelated
    # meanings instead of explaining anything, so they're dropped.
    base = {"action": "query", "prop": "extracts|pageprops", "ppprop": "disambiguation",
            "exintro": "1", "explaintext": "1", "redirects": "1", "format": "json"}
    if title is not None:
        return _query({**base, "titles": title}, allow_empty=False)[0], title
    terms = search_terms(question, course_id)
    if not terms:
        raise WebLookupUnavailable("No searchable keywords in this question.")
    # Wikipedia search needs every keyword to match, so long keyword lists often find nothing
    # relevant ("key feature kerberos protocol regarding message"). If so, search again with
    # OR between the keywords (finds "Kerberos (protocol)"), then with the first two keywords
    # ("stateful firewall"). Every query is the question's keywords only.
    words = terms.split()
    attempts = [terms]
    if len(words) > 1:
        attempts.append(" OR ".join(words))
    if len(words) > 2:
        attempts.append(" ".join(words[:2]))
    for query in attempts:
        pages = _query({**base, "generator": "search", "gsrsearch": query, "gsrlimit": str(SEARCH_RESULTS),
                        "gsrnamespace": "0", "exlimit": "max"}, allow_empty=True)
        page = _best_match(question, pages, profile.subject) if pages else None
        if page is not None:
            return page, query
    raise WebLookupUnavailable("No sufficiently relevant public article was found.")


def _query(params: dict, allow_empty: bool) -> list[dict]:
    """The usable pages for one MediaWiki query. Network or format problems raise WebLookupFailed."""
    try:
        result = _fetch(Request(API + "?" + urlencode(params), headers=HEADERS))
        if allow_empty and "query" not in result:
            return []  # the search matched no article
        pages = result["query"]["pages"]
        if not isinstance(pages, dict) or not 1 <= len(pages) <= SEARCH_RESULTS:
            raise ValueError("Invalid encyclopedia pages")
        pages = [p for p in pages.values()
                 if isinstance(p, dict) and "missing" not in p
                 and isinstance(p.get("title"), str) and p["title"].strip()
                 and isinstance(p.get("extract"), str) and p["extract"].strip()
                 and "disambiguation" not in (p.get("pageprops") or {})]
        if not pages and not allow_empty:
            raise ValueError("Missing public article")
        return pages
    except (HTTPError, URLError, OSError, TimeoutError, ValueError, KeyError, TypeError) as exc:
        raise WebLookupFailed("Internet citation lookup failed; retry in local-only mode.") from exc


def _citation(title: str, sent: str) -> dict:
    return {
        "id": "web:wikipedia:" + title.replace(" ", "_"),
        "source": "Wikipedia: " + title,
        "source_type": "web",
        "url": BASE + quote(title.replace(" ", "_"), safe="()"),
        "search_query": sent,  # shown to the student: the only text that left the machine
    }


def lookup_reference(question: str, course_id: str | None = None) -> dict:
    """A further-reading citation (title and URL) for the question. Never fetches article text."""
    page, sent = _find_page(question, course_id)
    return _citation(page["title"], sent)


def lookup_public_sources(question: str, course_id: str | None = None) -> list[dict]:
    """One Wikipedia article for the question, as evidence for the Tutor's model.

    Only a curated article title or up to 6 keywords from the question are sent; retrieved
    course text never is. Terms listed in the course profile (acronyms such as DES) use a
    fixed title, since a plain search finds the wrong article for them; anything else is a
    Wikipedia search, and a hit that doesn't match the question is discarded.
    """
    page, sent = _find_page(question, course_id)
    found = page["title"]
    try:
        article = _article_text(found)
    except (HTTPError, URLError, OSError, TimeoutError, ValueError, KeyError, TypeError):
        article = page["extract"]  # the intro we already have is still a usable source
    return [{
        **_citation(found, sent),
        "text": _relevant_text(question, article),
        "page": 1, "chunk": 1, "similarity": 1.0,
    }]
