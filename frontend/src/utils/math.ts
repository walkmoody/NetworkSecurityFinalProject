export type MathPart = { kind: 'text' | 'inline' | 'display'; value: string }

// Models return answers as JSON, and a LaTeX command written with one backslash is read as a JSON
// escape: "\bmod" arrives as backspace+"mod", "\frac" as form feed+"rac", "\theta" as tab+"heta",
// "\rho" as carriage return+"ho", "\neq" as newline+"eq". Backspace and form feed never belong in
// prose, so they're always restored; tab, CR and LF only when followed by a common command's tail.
const LOST_ESCAPES: [RegExp, string][] = [
  // eslint-disable-next-line no-control-regex -- matching these control characters is the point
  [/\x08/g, '\\b'],
  // eslint-disable-next-line no-control-regex -- as above
  [/\x0c/g, '\\f'],
  [/\t(?=(?:heta|imes|au|ilde|riangle)(?![a-z])|ext)/g, '\\t'], // \text, \textbf, \textless…
  [/\r(?=(?:ho|ight|angle|floor|ceil|ightarrow)(?![a-z]))/g, '\\r'],
  [/\n(?=(?:eq|abla|eg|mid|ewline|exists|leftarrow|ightarrow)(?![a-z]))/g, '\\n'],
]
export const restoreLatexEscapes = (text: string) =>
  LOST_ESCAPES.reduce((t, [pattern, replacement]) => t.replace(pattern, replacement), text)

// $$…$$ and \[…\] are display math; \(…\) and $…$ are inline. A single-$ pair counts as math only
// when the opening $ is followed by a non-space and the closing $ is preceded by a non-space and
// not followed by a digit (the Pandoc rule), so prices like "$5 and $10" stay text.
const MATH = /\$\$([\s\S]{1,1000}?)\$\$|\\\[([\s\S]{1,1000}?)\\\]|\\\(([\s\S]{1,500}?)\\\)|(?<![\\$])\$(?=\S)([^$\n]{1,500}?)(?<=\S)\$(?!\d)/g

// Small models write "g^a mod p" inside math; plain "mod" renders as the italic letters m·o·d.
const tidy = (tex: string) => tex.trim().replace(/(?<![\\a-zA-Z])mod\b/g, '\\bmod ')

export const splitMath = (input: string): MathPart[] => {
  const text = restoreLatexEscapes(input)
  const parts: MathPart[] = []
  let last = 0
  for (const m of text.matchAll(MATH)) {
    const tex = m[1] ?? m[2] ?? m[3] ?? m[4]
    if (!tex?.trim()) continue
    if (m.index > last) parts.push({ kind: 'text', value: text.slice(last, m.index) })
    parts.push({ kind: m[1] !== undefined || m[2] !== undefined ? 'display' : 'inline', value: tidy(tex) })
    last = m.index + m[0].length
  }
  if (last < text.length) parts.push({ kind: 'text', value: text.slice(last) })
  return parts
}
