import { useEffect, useState } from 'react'
import { redirectIfUnauthorized } from './auth'

// Courses are the folders in the backend's data/ directory that have been indexed.
export const useCourses = () => {
  const [courses, setCourses] = useState<string[] | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    fetch('/api/courses', { credentials: 'same-origin' })
      .then((res) => (redirectIfUnauthorized(res), res.ok ? res.json() : Promise.reject(new Error(`Request failed (${res.status})`))))
      .then((data: { courses: string[] }) => setCourses(data.courses))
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
