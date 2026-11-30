import katex from 'katex'
import 'katex/dist/katex.min.css'
import { splitMath } from '../utils/math'

// Model output is untrusted: trust=false blocks \href, \url, \includegraphics and raw HTML
// commands, and the size/expansion limits stop a formula from blowing up the page.
const render = (tex: string, display: boolean) =>
  katex.renderToString(tex, {
    displayMode: display, throwOnError: false, trust: false, strict: 'ignore', maxSize: 20, maxExpand: 200,
  })

// Text with LaTeX math ($…$, $$…$$, \(…\), \[…\]) rendered by KaTeX; everything else stays
// plain React text, so it's escaped as usual. KaTeX and its fonts are bundled, so nothing is fetched.
export const MathText = ({ text }: { text: string }) => (
  <>
    {splitMath(text).map((part, i) =>
      part.kind === 'text' ? (
        part.value
      ) : (
        // KaTeX escapes the formula's text itself; with trust=false its output is safe markup.
        <span key={i} dangerouslySetInnerHTML={{ __html: render(part.value, part.kind === 'display') }} />
      ),
    )}
  </>
)
