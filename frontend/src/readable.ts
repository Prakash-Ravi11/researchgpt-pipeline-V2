/**
 * Display-only cleanup of PDF text: a word split by a hyphen at a line break
 * ("base-\nlines") is shown joined ("baselines"). The stored quote, its
 * character offsets and verification are untouched; this only affects reading.
 *
 * A real hyphenated compound cannot be told apart from a split word in a PDF,
 * so the hyphen is kept when the hyphenated form appears elsewhere in the same
 * text, or when the first part is a common compound prefix ("self-attention").
 */
const COMPOUND_PREFIXES = new Set([
  'self', 'non', 'multi', 'cross', 'well', 'state', 'end', 'open', 'zero', 'few', 'real', 'fine',
  'long', 'short', 'high', 'low', 'large', 'small', 'top', 'task', 'domain', 'reference', 'human',
  'data', 'model', 'query', 'document', 'sentence', 'token', 'word', 'user', 'rule',
])

const SPLIT_WORD = /([A-Za-z]+)-[ \t]*\r?\n[ \t]*([a-z]+)/g

export function readable(text: string): string {
  const joined = text.replace(SPLIT_WORD, (_match, left: string, right: string) => {
    const hyphenated = `${left}-${right}`
    const keep = COMPOUND_PREFIXES.has(left.toLowerCase())
      || new RegExp(`\\b${hyphenated}\\b`, 'i').test(text.replace(SPLIT_WORD, ' '))
    return keep ? hyphenated : left + right
  })
  return joined.replace(/\s*\r?\n\s*/g, ' ')
}
