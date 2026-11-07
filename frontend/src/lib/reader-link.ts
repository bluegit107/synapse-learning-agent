// 노트북 가운데 칸의 문서 보기로 가는 주소. 노트북 밖(원자문서·문서 관리·질문 페이지)에서 쓴다.
// 노트북 안에서는 페이지를 옮기지 않고 Workspace의 openSource/openDoc을 부른다.
export function mapHref(sourceId: string): string {
  return `/library?doc=${sourceId}&view=map`;
}

export function readerHref(sourceId: string, page?: number | null, atomicId?: string | null): string {
  const q = new URLSearchParams({ doc: sourceId, view: "reader" });
  if (page) q.set("page", String(page));
  if (atomicId) q.set("atom", atomicId); // 하이라이트할 원문 조각은 이 원자문서에서 가져온다
  return `/library?${q}`;
}
