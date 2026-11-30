export function preferenceDocument(dataset) {
  const links = new Map();
  return {
    documentElement: { dataset },
    createElement: (tagName) => ({ tagName }),
    getElementById: (id) => links.get(id) || null,
    head: { appendChild(link) { links.set(link.id, link); } },
  };
}
