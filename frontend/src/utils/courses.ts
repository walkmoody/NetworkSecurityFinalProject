import { useEffect, useState } from 'react'
import { redirectIfUnauthorized } from './auth'

// Opened without ?course= (Home cards, Navbar links), the Tutor and Quiz use the first course in
// the list. This class goes first when it's indexed; the others follow alphabetically.
export const DEFAULT_COURSE = 'NetworkSecurity'
const defaultFirst = (courses: string[]) =>
  [...courses].sort((a, b) => Number(b === DEFAULT_COURSE) - Number(a === DEFAULT_COURSE))

// Courses are the folders in the backend's data/ directory that have been indexed.
export const useCourses = () => {
  const [courses, setCourses] = useState<string[] | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    fetch('/api/courses', { credentials: 'same-origin' })
      .then((res) => (redirectIfUnauthorized(res), res.ok ? res.json() : Promise.reject(new Error(`Request failed (${res.status})`))))
      .then((data: { courses: string[] }) => setCourses(defaultFirst(data.courses)))
      .catch(() => setError('Could not load your courses. Is the backend running?'))
  }, [])

  return { courses, error }
}

export type CourseProfile = { course_id: string; subject: string; suggestions: string[] }

// Example questions and subject for a course, from course_profiles/<course>.json or defaults.
export const useCourseProfile = (course: string) => {
  const [profile, setProfile] = useState<CourseProfile | null>(null)

  useEffect(() => {
    if (!course) return
    let cancelled = false
    fetch(`/api/courses/${encodeURIComponent(course)}/profile`, { credentials: 'same-origin' })
      .then((res) => (redirectIfUnauthorized(res), res.ok ? res.json() : null))
      .then((data: CourseProfile | null) => { if (!cancelled) setProfile(data) })
      .catch(() => undefined)
    return () => { cancelled = true }
  }, [course])

  return profile?.course_id === course ? profile : null
}
