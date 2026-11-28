# Course profiles (optional)

A course works without a profile: add `data/<CourseName>/`, approve the documents, and the app
uses the folder name as the course subject and finds Wikipedia articles by keyword search.

A profile named after the course folder, `course_profiles/<CourseName>.json`, can refine that:

```json
{
  "subject": "operating systems",
  "topics": [
    {"pattern": "\\b(?:tlb|translation lookaside buffer)\\b", "article": "Translation lookaside buffer"}
  ],
  "suggestions": [
    "What is the difference between a process and a thread?",
    "How does paging work?"
  ]
}
```

| Field | Used for | Default |
|---|---|---|
| `subject` | The Tutor's system prompt ("You are a course tutor for ...") and judging which search result is relevant. Never sent over the network. | The folder name split into words |
| `topics` | Terms a plain Wikipedia search gets wrong, usually acronyms. Each `pattern` is a case-insensitive regular expression matched against the question; the first match sends only the fixed `article` title. Check that each title exists on Wikipedia. | None: keyword search |
| `suggestions` | Up to 5 example questions on the Tutor page | Three general study questions |

All fields are optional. An invalid file is ignored with a warning in the backend log, and the
defaults are used. Profiles are tracked in Git, so review them like code. They are kept out of
`data/` because only the PDF and text documents there are hash-checked.

[NetworkSecurity.json](NetworkSecurity.json) is the profile for the CS5342 lecture slides.
