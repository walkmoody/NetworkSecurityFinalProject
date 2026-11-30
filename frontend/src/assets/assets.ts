// Response shapes returned by the backend API (backend/app.py).

// Public quiz shape returned by the backend. Answer keys never leave the server.
export type QuizQuestion = {
  question_id: string
  type: 'multiple_choice' | 'true_false' | 'open_ended'
  text: string
  options: Record<string, string>
  max_points: number
}

export type Quiz = {
  quiz_id: string
  attempt_id: string
  course_id: string
  status: string
  questions: QuizQuestion[]
}

// source_type 'course': a chunk of an approved course document (title = file, page set).
// source_type 'web': an opt-in Wikipedia further-reading link (page null, source_url set).
export type QuizCitation = {
  chunk_id: string
  document_id: string
  title: string
  page: number | null
  source_type: 'course' | 'web'
  source_url: string | null
  // web only: exactly what was sent to Wikipedia (question keywords, or a curated title)
  search_query?: string | null
}

export type QuizResult = {
  attempt_id: string
  status: 'graded'
  points_awarded: number
  max_points: number
  results: {
    question_id: string
    points_awarded: number
    max_points: number
    feedback: string
    citations: QuizCitation[]
  }[]
}
