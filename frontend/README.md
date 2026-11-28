# Frontend

React + TypeScript + Vite frontend for TutorBot, styled with Tailwind CSS.

Every page talks to the local backend (`backend/app.py`) through Vite's `/api` proxy:

- **Login**: the first visit creates the account; after that it signs in. The backend checks the password and owns the session (an HttpOnly cookie), so the page never stores the password or the token.
- **Home**: an overview and the classes indexed in the knowledge base.
- **Tutor**: answers questions from the course documents, with citations. An opt-in box adds a Wikipedia source.
- **Quiz**: generates a quiz from the course documents, then grades it with cited feedback. An opt-in box adds a Wikipedia further-reading link to each question.

Start the backend first (`./run.sh` from the repository root starts both).

## Requirements

- [Node.js](https://nodejs.org/) 20.19+ or 22.12+ (npm is included)

## Running it

From the `frontend` folder:

```bash
npm install   # first time, and whenever package.json changes
npm run dev
```

Then open the URL it prints, usually http://localhost:5173. Saving a file updates the page automatically.

## Other commands

| Command | What it does |
|---|---|
| `npm run build` | Type-checks and builds a production version into `dist/` |
| `npm run preview` | Serves the `dist/` build locally to test it |
| `npm run lint` | Runs the linter (oxlint) |

## Project layout

```
src/
├── App.tsx            # Routes; pages that need a login sit inside LoggedInLayout
├── main.tsx           # App entry point
├── index.css          # Tailwind import
├── pages/             # Login, Home, Tutor, Quiz
├── components/        # Navbar, ClassCard, ThoughtLine (from React Bits)
├── assets/assets.ts   # Types for the quiz API's responses
└── utils/             # API calls: auth.ts, courses.ts, quizApi.ts
```
