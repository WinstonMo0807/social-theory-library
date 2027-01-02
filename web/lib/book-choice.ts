import type { Work } from "./data";

// One vote per work, even when the reader opened several files or editions.
export const workKey = (book: Work) => book.workId || book.slug;
type Feature = { key: string; label: string; weight: number };
export type Choice = { book: Work; reason: string };
export type Preference = { book: Work; weight: number };

function features(book: Work): Feature[] {
  const groups = [
    ["topic", book.topics, 5], ["school", book.theories, 4],
    ["subject", book.subdisciplines, 3], ["author", book.authors, 3],
    ["discipline", book.disciplines, 1],
  ] as const;
  return groups.flatMap(([kind, values, weight]) => (values || [])
    .filter(row => row.slug && row.name)
    .map(row => ({ key: kind + "/" + row.slug, label: row.name, weight })));
}

export function readingPreferences(rows: { book: Work; ratio: number; time: number }[], now: number): Preference[] {
  const byWork = new Map<string, Preference>();
  for (const { book, ratio, time } of rows) {
    if (!Number.isFinite(time) || !Number.isFinite(ratio) || ratio <= 0) continue;
    const elapsedDays = Math.max(0, now - time) / 86400000;
    if (elapsedDays > 180) continue;
    // A page position is a weak signal, even at the end of a volume.
    const weight = (0.2 + Math.min(ratio, 0.5)) * Math.pow(0.5, elapsedDays / 30);
    if (weight > (byWork.get(workKey(book))?.weight ?? 0)) byWork.set(workKey(book), { book, weight });
  }
  return [...byWork.values()].sort((a, b) => b.weight - a.weight).slice(0, 10);
}

export function nextBookChoice(pool: Work[], preferences: Preference[], seen: ReadonlySet<string>,
  last: Work, turn: number): Choice | undefined {
  const interest = new Map<string, number>();
  const seeds = new Set(preferences.map(row => workKey(row.book)));
  for (const { book, weight } of preferences) {
    for (const { key } of features(book)) {
      interest.set(key, Math.max(-2, Math.min(2, (interest.get(key) || 0) + weight)));
    }
  }
  const unique = new Map<string, Work>();
  for (const book of pool) {
    const key = workKey(book);
    if (book.slug && !seeds.has(key) && !seen.has(key) && !unique.has(key)) unique.set(key, book);
  }
  const rest = [...unique.values()].map(book => {
    const tags = features(book);
    const scores = tags.map(tag => ({ ...tag, score: tag.weight * (interest.get(tag.key) || 0) }))
      .sort((a, b) => b.score - a.score);
    const score = scores.reduce((sum, row) => sum + row.score, 0);
    return { book, score, tags, reason: score > 0 && scores[0]?.score > 0 ? scores[0].label : "" };
  });
  // Only diversify against the last *displayed* title; a click may change the preference weights.
  const previous = new Set(features(last).map(tag => tag.key));
  const explore = turn % 5 === 0 && rest.some(row => row.score === 0);
  let best: Choice | undefined;
  let highest = -Infinity;
  for (const { book, reason, tags, score } of rest) {
    if (explore && score !== 0) continue;
    const overlap = tags.filter(t => previous.has(t.key)).reduce((sum, tag) =>
      sum + (tag.key.startsWith("author/") ? 7 : tag.weight / 4), 0);
    // Don't promote a book with negative feedback over a neutral one just to vary authors.
    const utility = score < 0 ? score - overlap - 10 : Math.max(score > 0 ? score * 0.15 : -1, score - overlap);
    if (utility > highest) {
      highest = utility;
      best = { book, reason };
    }
  }
  return best;
}
