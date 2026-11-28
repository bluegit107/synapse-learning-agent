// 노트북 밖 화면에서 원문·지도·개념으로 가는 주소 — 모두 /open을 거쳐 그 자료가 든 노트북으로 간다(app/(app)/open).
// 노트북 안에서는 주소를 쓰지 않고 useNotebookNav()로 노트북 탭을 연다. 옛 서재(/library)·원자문서(/atomics)로는 보내지 않는다(2026-11-17).
function openHref(q: Record<string, string | number | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) if (v !== null && v !== undefined && v !== "") p.set(k, String(v));
  return `/open?${p}`;
}

export function mapHref(sourceId: string): string {
  return openHref({ doc: sourceId, view: "map" });
}

export function readerHref(sourceId: string, page?: number | null): string {
  return openHref({ doc: sourceId, page });
}

/** 원자문서 → 그 원문 쪽 */
export function atomHref(atomicId: string): string {
  return openHref({ atom: atomicId });
}

/** 개념 → 그 개념이 나온 자료의 노트북 관계망 */
export function conceptHref(entityId: string): string {
  return openHref({ node: entityId });
}
