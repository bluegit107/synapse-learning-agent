// API 클라이언트. access token은 메모리에만 둔다 — localStorage에 안 넣는다.
// refresh는 httpOnly 쿠키가 자동으로 오간다(credentials: "include").
import type {
  AdminOverviewOut,
  FeedbackReason,
  AccessOut,
  AtomicLocationOut,
  AuthProvidersOut,
  ConsentOut,
  CardDue,
  CohortOut,
  CollectionOut,
  LearningAssist,
  ClassSlot,
  CourseIn,
  Milestone,
  MockAttemptOut,
  MockExamOut,
  StudioDocKind,
  StudioDocOut,
  Task,
  TaskInput,
  ConceptLearningOut,
  DocProfile,
  ConceptReviewEdit,
  ConceptReviewOut,
  ConceptSuggestionOut,
  DocumentMapOut,
  DocumentStructureOut,
  DocumentTextOut,
  ConceptExplainOut,
  GraphNodeDetailOut,
  GraphResponse,
  IsolatedNodeOut,
  MergeSuggestionOut,
  AssistantResponse,
  AssistantRunDetail,
  AssistantRunPage,
  AssistantSession,
  PlanSuggestion,
  RelationReviewOut,
  ReviewHubStatsOut,
  ReviewSessionOut,
  ScopedSessionIn,
  SourceDocumentOut,
  TagStatOut,
  TokenResponse,
  UploadResponse,
  UserOut,
  CourseItemOut,
  QuizOut,
  RecordingOut,
  TranscriptSegmentOut,
  InkStroke,
  PageNoteOut,
  UsageLimitsOut,
  UsageOut,
} from "./types";
import type { StreamEvent } from "./assistant-stream";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

let accessToken: string | null = null;

export function setAccessToken(token: string | null) {
  accessToken = token;
}

export function getAccessToken() {
  return accessToken;
}

// — 외부 AI 전송 동의가 없어서 막힌 요청(업로드·확인·승격·질문)
export function isConsentRequired(err: unknown): boolean {
  return err instanceof ApiError && err.status === 403 && err.message === "consent_required";
}

// — 사용량 한도에 닿아 막힌 요청(429 usage_limit). 막혔으면 초기화 시각(모르면 ""), 아니면 null
export function usageLimitResetsAt(err: unknown): string | null {
  if (!(err instanceof ApiError) || err.status !== 429) return null;
  try {
    const d = JSON.parse(err.message) as { code?: string; resets_at?: string | null };
    return d.code === "usage_limit" ? (d.resets_at ?? "") : null;
  } catch {
    return null;
  }
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

// 이용 코드가 없거나 권한이 끊긴 계정이 기능을 불렀다(403 access_required) — AuthProvider가 계정 상태를 다시 읽어
// RequireAuth가 코드 입력 화면(/access)으로 보내게 한다. 쓰는 도중 권한이 만료·폐기된 경우가 여기로 온다.
let onAccessRequired: (() => void) | null = null;
export function setAccessRequiredHandler(fn: (() => void) | null) {
  onAccessRequired = fn;
}

function noteForbidden(res: Response): void {
  if (res.status !== 403 || !onAccessRequired) return;
  res.clone().json().then((b) => {
    if (b?.detail === "access_required") onAccessRequired?.();
  }, () => {});
}

// 세션 만료를 AuthProvider에 알리는 콜백 — refresh가 실패하면 user를 비워 /login으로 보낸다.
let onSessionExpired: (() => void) | null = null;
export function setSessionExpiredHandler(fn: (() => void) | null) {
  onSessionExpired = fn;
}

// refresh는 한 번에 하나만 나가게 한다(single-flight). 병렬 요청 두 개가 동시에 401을 받아 각자
// refresh하면, 두 번째는 이미 회전된 토큰을 다시 제출한 셈이라 백엔드 재사용 탐지가 family 전체를
// 폐기하고 사용자가 로그아웃된다(예: /diagnosis의 Promise.all).
let refreshInFlight: Promise<boolean> | null = null;

function tryRefresh(): Promise<boolean> {
  refreshInFlight ??= (async () => {
    try {
      const res = await fetch(`${API_BASE}/auth/refresh`, { method: "POST", credentials: "include" });
      if (!res.ok) return false;
      const data: TokenResponse = await res.json();
      setAccessToken(data.access_token);
      return true;
    } catch {
      return false;
    }
  })().finally(() => {
    refreshInFlight = null;
  });
  return refreshInFlight;
}

async function request<T>(path: string, options: RequestInit = {}, allowRetry = true): Promise<T> {
  const headers = new Headers(options.headers);
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(`${API_BASE}${path}`, { ...options, headers, credentials: "include" });

  // /auth/* 자체의 401(잘못된 비밀번호 등)은 refresh로 재시도하지 않는다.
  if (res.status === 401 && allowRetry && !path.startsWith("/auth/")) {
    const refreshed = await tryRefresh();
    if (refreshed) return request<T>(path, options, false);
    setAccessToken(null);
    onSessionExpired?.();
  }

  noteForbidden(res);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      // 응답 본문이 JSON이 아닌 경우 statusText를 그대로 쓴다
    }
    throw new ApiError(res.status, detail);
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// SSE 스트림(POST) — EventSource는 GET만 되고 헤더(Authorization)를 못 실어서 fetch + ReadableStream으로 읽는다.
// 이벤트 블록("event: x\ndata: {...}\n\n")마다 onEvent를 부른다. ":"로 시작하는 줄은 keepalive 주석이라 버린다.
async function requestStream(
  path: string,
  body: unknown,
  onEvent: (e: StreamEvent) => void,
  signal?: AbortSignal,
  allowRetry = true,
): Promise<void> {
  const headers = new Headers({ "Content-Type": "application/json", Accept: "text/event-stream" });
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
  const res = await fetch(`${API_BASE}${path}`, { method: "POST", body: JSON.stringify(body), headers, credentials: "include", signal });
  if (res.status === 401 && allowRetry) {
    if (await tryRefresh()) return requestStream(path, body, onEvent, signal, false);
    setAccessToken(null);
    onSessionExpired?.();
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const b = await res.json();
      detail = typeof b.detail === "string" ? b.detail : JSON.stringify(b.detail ?? b);
    } catch {
      // 본문이 JSON이 아니면 statusText
    }
    throw new ApiError(res.status, detail);
  }
  if (!res.body) throw new ApiError(0, "stream unsupported");
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += value.replace(/\r\n/g, "\n");
    let cut: number;
    while ((cut = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, cut);
      buf = buf.slice(cut + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      }
      if (data.length) onEvent({ event, data: JSON.parse(data.join("\n")) });
    }
  }
}

// 원본 파일(PDF 뷰어용) — request와 같은 인증·refresh, 본문은 바이트로
async function requestBytes(path: string, allowRetry = true): Promise<ArrayBuffer> {
  const headers = new Headers();
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
  const res = await fetch(`${API_BASE}${path}`, { headers, credentials: "include" });
  if (res.status === 401 && allowRetry) {
    if (await tryRefresh()) return requestBytes(path, false);
    setAccessToken(null);
    onSessionExpired?.();
  }
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  return res.arrayBuffer();
}

// 업로드 진행률이 필요해서 XHR을 쓴다(fetch는 업로드 진행 이벤트가 없다). 401이면 refresh 후 한 번 더.
function uploadWithProgress(file: File, onProgress: (fraction: number) => void, allowRetry = true): Promise<UploadResponse> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE}/documents`);
    xhr.withCredentials = true;
    if (accessToken) xhr.setRequestHeader("Authorization", `Bearer ${accessToken}`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onerror = () => reject(new ApiError(0, "네트워크 오류로 올리지 못했습니다"));
    xhr.onload = async () => {
      if (xhr.status === 401 && allowRetry) {
        if (await tryRefresh()) return uploadWithProgress(file, onProgress, false).then(resolve, reject);
        setAccessToken(null);
        onSessionExpired?.();
      }
      if (xhr.status >= 200 && xhr.status < 300) return resolve(JSON.parse(xhr.responseText) as UploadResponse);
      let detail = xhr.statusText;
      try {
        const body = JSON.parse(xhr.responseText);
        detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
      } catch {
        // 본문이 JSON이 아니면 statusText
      }
      reject(new ApiError(xhr.status, detail));
    };
    const form = new FormData();
    form.append("file", file);
    xhr.send(form);
  });
}

export const api = {
  // --- 인증 ---
  register: (email: string, password: string, display_name?: string, access_code?: string) =>
    request<TokenResponse>("/auth/register", { method: "POST", body: JSON.stringify({ email, password, display_name, access_code }) }),
  login: (email: string, password: string) =>
    request<TokenResponse>("/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }),
  me: () => request<UserOut>("/auth/me"),
  updateSettings: (body: { locale?: "ko" | "en"; requested_plan?: "beta" | "plus" | "pro" }) =>
    request<UserOut>("/auth/settings", { method: "PATCH", body: JSON.stringify(body) }),
  // 이용 코드 등록(alembic 0030) — 틀리면 400 invalid_access_code, 너무 많이 틀리면 429
  redeemAccess: (code: string) => request<AccessOut>("/auth/access/redeem", { method: "POST", body: JSON.stringify({ code }) }),
  logout: () => request<void>("/auth/logout", { method: "POST" }),
  // 계정 삭제(개인정보 보호법 제36조, 11-28) — 이메일을 다시 써서 확인. 되돌릴 수 없다
  deleteAccount: (confirmEmail: string) => request<void>("/auth/me", { method: "DELETE", body: JSON.stringify({ confirm_email: confirmEmail }) }),
  silentRefresh: tryRefresh,
  providers: () => request<AuthProvidersOut>("/auth/providers"),
  // 구글 로그인은 fetch가 아니라 페이지 이동이다 — 백엔드가 구글로 보내고, 돌아오면 refresh 쿠키를 심은 뒤 next로 보낸다
  googleStartUrl: (next = "/") => `${API_BASE}/auth/google/start?next=${encodeURIComponent(next)}`,
  consents: () => request<ConsentOut[]>("/auth/consents"),
  setConsent: (granted: boolean, version: string) =>
    request<void>("/auth/consents", {
      method: "POST",
      body: JSON.stringify({ kind: "llm_third_party", granted, version }),
    }),

  // --- 문서 ---
  uploadDocument: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<UploadResponse>("/documents", { method: "POST", body: form });
  },
  uploadDocumentWithProgress: uploadWithProgress,
  listDocuments: () => request<SourceDocumentOut[]>("/documents"),
  setDocumentOrder: (sourceIds: string[]) =>
    request<void>("/documents/order", { method: "PUT", body: JSON.stringify({ source_ids: sourceIds }) }),
  setDocumentWeek: (sourceId: string, week: number | null) =>
    request<void>(`/documents/${sourceId}/week`, { method: "PUT", body: JSON.stringify({ week }) }),

  // --- 노트북 수업 화면 — 녹음·전사·원문 위 필기·쪽 메모 ---
  startRecording: (body: { collection_id: string; source_id?: string | null; title?: string }) =>
    request<RecordingOut>("/recordings", { method: "POST", body: JSON.stringify(body) }),
  listRecordings: (collectionId: string) => request<RecordingOut[]>(`/recordings?collection=${collectionId}`),
  getRecording: (id: string) => request<RecordingOut>(`/recordings/${id}`),
  addRecordingChunk: (id: string, audio: Blob, tStartMs: number, tEndMs: number, page: number | null, sourceId: string | null, follow = false) => {
    const form = new FormData();
    const ext = audio.type.includes("mp4") ? "mp4" : audio.type.includes("ogg") ? "ogg" : "webm";
    form.append("file", audio, `chunk.${ext}`);
    form.append("t_start_ms", String(Math.round(tStartMs)));
    form.append("t_end_ms", String(Math.round(tEndMs)));
    if (page) form.append("page", String(page));
    if (sourceId) form.append("source_id", sourceId);   // 보던 자료
    if (follow) form.append("follow", "true");          // '쪽 따라가기'를 켰을 때만 서버가 말 내용으로 그 자료의 쪽을 찾는다(12-03 기본 끔)
    return request<TranscriptSegmentOut | null>(`/recordings/${id}/chunks`, { method: "POST", body: form });
  },
  translateSegment: (recordingId: string, seq: number) =>
    request<{ seq: number; text: string }>(`/recordings/${recordingId}/segments/${seq}/translate`, { method: "POST" }),
  stopRecording: (id: string, durationMs: number) =>
    request<RecordingOut>(`/recordings/${id}/stop`, { method: "POST", body: JSON.stringify({ duration_ms: Math.round(durationMs) }) }),
  suggestPageNote: (id: string, sourceId: string, page: number, uptoSeq?: number | null, cueSeq?: number | null) =>
    request<PageNoteOut | null>(`/recordings/${id}/notes`, {
      method: "POST", body: JSON.stringify({ source_id: sourceId, page, upto_seq: uptoSeq ?? null, cue_seq: cueSeq ?? null }),
    }),
  // 스튜디오 퀴즈 — 누르면 만든다(429 = 사용량 한도)
  createQuiz: (body: { collection_id: string; n: number; focus: "all" | "weak" }) =>
    request<QuizOut>("/quizzes", { method: "POST", body: JSON.stringify(body) }),
  listQuizzes: (collectionId: string) => request<QuizOut[]>(`/quizzes?collection=${collectionId}`),
  // 모의고사(P0-3) — 족보 파일·출제 경향 메모는 선택. 족보는 글만 읽어 스타일 분석에 쓰고 저장하지 않는다
  createMockExam: (body: { collection_id: string; n: number; hint?: string; time_limit_min?: number | null; file?: File | null }) => {
    const form = new FormData();
    form.append("collection_id", body.collection_id);
    form.append("n", String(body.n));
    if (body.hint?.trim()) form.append("hint", body.hint.trim());
    if (body.time_limit_min) form.append("time_limit_min", String(body.time_limit_min));
    if (body.file) form.append("file", body.file);
    return request<MockExamOut>("/mock-exams", { method: "POST", body: form });
  },
  adminOverview: () => request<AdminOverviewOut>("/admin/overview"),
  timetable: () => request<ClassSlot[]>("/timetable"),
  addClassSlot: (body: Omit<ClassSlot, "id">) => request<ClassSlot>("/timetable", { method: "POST", body: JSON.stringify(body) }),
  deleteClassSlot: (id: string) => request<void>(`/timetable/${id}`, { method: "DELETE" }),
  saveCourse: (body: CourseIn) => request<ClassSlot[]>("/timetable/courses", { method: "PUT", body: JSON.stringify(body) }),
  deleteCourse: (collectionId: string) => request<void>(`/timetable/courses/${collectionId}`, { method: "DELETE" }),
  createStudioDoc: (collectionId: string, kind: StudioDocKind) =>
    request<StudioDocOut>("/studio", { method: "POST", body: JSON.stringify({ collection_id: collectionId, kind }) }),
  listStudioDocs: (collectionId: string) => request<StudioDocOut[]>(`/studio?collection=${collectionId}`),
  getStudioDoc: (id: string) => request<StudioDocOut>(`/studio/${id}`),
  listMockExams: (collectionId: string) => request<MockExamOut[]>(`/mock-exams?collection=${collectionId}`),
  getMockExam: (id: string) => request<MockExamOut>(`/mock-exams/${id}`),
  submitMockExam: (id: string, answers: { item_id: string; choice?: number | null; text?: string | null; self_score?: number | null }[]) =>
    request<MockAttemptOut>(`/mock-exams/${id}/attempts`, { method: "POST", body: JSON.stringify({ answers }) }),
  getQuiz: (id: string) => request<QuizOut>(`/quizzes/${id}`),
  submitQuiz: (id: string, answers: { item_id: string; choice: number }[]) =>
    request<{ correct: number; total: number }>(`/quizzes/${id}/attempts`, { method: "POST", body: JSON.stringify({ answers }) }),
  deleteQuiz: (id: string) => request<void>(`/quizzes/${id}`, { method: "DELETE" }),
  usageLimits: () => request<UsageLimitsOut>("/usage/limits"),
  usage: (days = 30) => request<UsageOut>(`/usage?days=${days}`),
  // 강의 전사 가져오기 — [mm:ss]·SRT·VTT·문단 글을 '녹음'으로. 노트북에서 실시간처럼 재생한다
  importTranscript: (body: { collection_id: string; source_id?: string | null; title?: string; text: string }) =>
    request<RecordingOut>("/recordings/import", { method: "POST", body: JSON.stringify(body) }),
  getInk: (sourceId: string, page: number) => request<{ page: number; strokes: InkStroke[] }>(`/ink/${sourceId}/${page}`),
  putInk: (sourceId: string, page: number, strokes: InkStroke[]) =>
    request<void>(`/ink/${sourceId}/${page}`, { method: "PUT", body: JSON.stringify({ strokes }) }),
  listPageNotes: (sourceId: string, page?: number) =>
    request<PageNoteOut[]>(`/notes?source=${sourceId}${page ? `&page=${page}` : ""}`),
  addPageNote: (body: { source_id: string; page: number; x: number; y: number; text: string }) =>
    request<PageNoteOut>("/notes", { method: "POST", body: JSON.stringify(body) }),
  updatePageNote: (id: string, body: { x?: number; y?: number; text?: string }) =>
    request<PageNoteOut>(`/notes/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deletePageNote: (id: string) => request<void>(`/notes/${id}`, { method: "DELETE" }),
  // 자료 묶음(폴더형)
  listCollections: () => request<CollectionOut[]>("/collections"),
  createCollection: (name: string) => request<CollectionOut>("/collections", { method: "POST", body: JSON.stringify({ name }) }),
  updateCollection: (id: string, body: { name?: string; position?: number; icon?: string }) =>
    request<CollectionOut>(`/collections/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteCollection: (id: string) => request<void>(`/collections/${id}`, { method: "DELETE" }),
  deleteDocument: (sourceId: string) => request<void>(`/documents/${sourceId}`, { method: "DELETE" }),
  moveDocument: (sourceId: string, collectionId: string | null) =>
    request<void>(`/documents/${sourceId}/collection`, { method: "PUT", body: JSON.stringify({ collection_id: collectionId }) }),
  documentStructure: (sourceId: string) => request<DocumentStructureOut>(`/documents/${sourceId}/structure`),
  confirmDocument: (sourceId: string) =>
    request<SourceDocumentOut>(`/documents/${sourceId}/confirm`, { method: "POST" }),
  cancelDocument: (sourceId: string) =>
    request<SourceDocumentOut>(`/documents/${sourceId}/cancel`, { method: "POST" }),
  getAtomic: (atomicId: string) => request<AtomicLocationOut>(`/atomics/${atomicId}`),
  // 원문 뷰어·학습 지도
  documentFile: (sourceId: string) => requestBytes(`/documents/${sourceId}/file`),
  studioDocx: (docId: string) => requestBytes(`/studio/${docId}/docx`),
  studioAudio: (docId: string) => requestBytes(`/studio/${docId}/audio`),
  studioSlide: (docId: string, n: number) => requestBytes(`/studio/${docId}/slides/${n}`),
  studioAsset: (docId: string, name: string) => requestBytes(`/studio/${docId}/asset/${name}`),
  cardsAnki: (collectionId: string) => requestBytes(`/cards/export/anki?collection=${collectionId}`),
  documentText: (sourceId: string) => request<DocumentTextOut>(`/documents/${sourceId}/text`),
  documentMap: (sourceId: string) => request<DocumentMapOut>(`/documents/${sourceId}/map`),
  notebookCurriculum: (collectionId: string) => request<{ collection_id: string; chapters: { week: number | null; map: DocumentMapOut }[] }>(`/collections/${collectionId}/curriculum`),
  setDocumentProfile: (sourceId: string, profile: DocProfile) =>
    request<{ profile: DocProfile }>(`/documents/${sourceId}/profile`, { method: "PATCH", body: JSON.stringify({ profile }) }),
  // 개념 검수 — 사람이 골격 개념을 고친다(HITL)
  conceptReview: (sourceId: string) => request<ConceptReviewOut>(`/documents/${sourceId}/review`),
  editConcept: (sourceId: string, cid: string, body: ConceptReviewEdit) =>
    request<ConceptReviewOut>(`/documents/${sourceId}/review/concepts/${cid}`, { method: "PATCH", body: JSON.stringify(body) }),
  addConcept: (sourceId: string, body: { name: string; definition?: string; topic: number }) =>
    request<ConceptReviewOut>(`/documents/${sourceId}/review/concepts`, { method: "POST", body: JSON.stringify(body) }),
  conceptSuggestions: (sourceId: string) => request<ConceptSuggestionOut[]>(`/documents/${sourceId}/review/suggestions`),

  // --- 질의응답(학습 도우미) ---
  assistant: (question: string, sessionId?: string | null) =>
    request<AssistantResponse>("/assistant", { method: "POST", body: JSON.stringify({ question, session_id: sessionId ?? null }) }),
  // 같은 실행을 진행 이벤트로 — 마지막 done 이벤트의 data가 AssistantResponse
  // collectionId = 노트북 맥락 — 자료 검색을 그 노트북 문서로만
  // collectionId = 노트북 도우미, lobby = 로비 도우미(원문 대신 수업 정보·일정·복습·퀴즈, 개념 질문은 노트북으로)
  assistantStream: (question: string, onEvent: (e: StreamEvent) => void, signal?: AbortSignal, sessionId?: string | null,
    collectionId?: string | null, lobby = false) =>
    requestStream("/assistant/stream", { question, session_id: sessionId ?? null, collection_id: collectionId ?? null, lobby }, onEvent, signal),
  courseItems: (collectionId?: string) => request<CourseItemOut[]>(`/course-items${collectionId ? `?collection=${collectionId}` : ""}`),
  deleteCourseItem: (id: string) => request<void>(`/course-items/${id}`, { method: "DELETE" }),
  extractCourseInfo: (recordingId: string) => request<CourseItemOut[]>(`/recordings/${recordingId}/course-info`, { method: "POST" }),
  // 실행 기록·질문 세션(B1) — 저장된 것을 읽기만 한다(LLM 호출 없음)
  assistantRuns: (opts: { limit?: number; before?: string | null; sessionId?: string | null } = {}) => {
    const q = new URLSearchParams({ limit: String(opts.limit ?? 20) });
    if (opts.before) q.set("before", opts.before);
    if (opts.sessionId) q.set("session_id", opts.sessionId);
    return request<AssistantRunPage>(`/assistant/runs?${q}`);
  },
  assistantRun: (runId: string) => request<AssistantRunDetail>(`/assistant/runs/${runId}`),
  assistantSessions: (limit = 20, opts: { scope?: "library" | "lobby" | "notebook"; collection?: string } = {}) => {
    const q = new URLSearchParams({ limit: String(limit) });
    if (opts.scope) q.set("scope", opts.scope);
    if (opts.collection) q.set("collection", opts.collection);
    return request<AssistantSession[]>(`/assistant/sessions?${q}`);
  },
  // 중단 — 스트림은 계속 읽는다(서버가 모은 근거로 부분 답을 보내고 done으로 끝낸다)
  cancelAssistantRun: (runId: string) => request<{ run_id: string; cancelling: boolean }>(`/assistant/runs/${runId}/cancel`, { method: "POST" }),

  // --- 복습 ---
  dueCards: (limit = 20) => request<CardDue[]>(`/cards/due?limit=${limit}`),
  cardsBatch: (ids: string[]) =>
    request<CardDue[]>("/cards/batch", { method: "POST", body: JSON.stringify({ ids }) }),
  cardFeedback: (cardId: string, vote: "up" | "down" | null, reason: FeedbackReason | null = null) =>
    request<void>(`/cards/${cardId}/feedback`, { method: "POST", body: JSON.stringify({ vote, reason }) }),
  reviewCard: (cardId: string, rating: 1 | 2 | 3 | 4, latencyMs: number) =>
    request<{ next_due: string; state: string }>(`/cards/${cardId}/review`, {
      method: "POST",
      body: JSON.stringify({ rating, latency_ms: latencyMs }),
    }),
  cardConcepts: (ids: string[]) =>
    request<ConceptLearningOut[]>("/cards/concepts", { method: "POST", body: JSON.stringify({ ids }) }),
  statsByTag: () => request<TagStatOut[]>("/cards/stats/by-tag"),
  sessionFromCohort: (community: number) =>
    request<ReviewSessionOut>(`/cards/sessions/from-cohort/${community}`, { method: "POST" }),
  reviewStats: (q: { days?: number; collection?: string | null; source?: string | null } = {}) => {
    const p = new URLSearchParams({ days: String(q.days ?? 30), tz: Intl.DateTimeFormat().resolvedOptions().timeZone });
    if (q.collection) p.set("collection", q.collection);
    if (q.source) p.set("source", q.source);
    return request<ReviewHubStatsOut>(`/cards/stats/reviews?${p}`);
  },
  scopedSession: (body: ScopedSessionIn) =>
    request<ReviewSessionOut>("/cards/sessions/scoped", { method: "POST", body: JSON.stringify(body) }),
  sessionFromIsolated: () => request<ReviewSessionOut>("/cards/sessions/from-isolated", { method: "POST" }),

  // --- 진단(노드군) ---
  cohorts: (kind?: string, limit = 20) =>
    request<CohortOut[]>(`/graph/cohorts?limit=${limit}${kind ? `&kind=${kind}` : ""}`),
  isolated: () => request<IsolatedNodeOut[]>("/graph/isolated"),

  // --- 그래프 탐색 뷰 ---
  graph: (params: { anchor?: string; depth?: number; budget?: number } = {}) => {
    const q = new URLSearchParams();
    if (params.anchor) q.set("anchor", params.anchor);
    if (params.depth) q.set("depth", String(params.depth));
    if (params.budget) q.set("budget", String(params.budget));
    const qs = q.toString();
    return request<GraphResponse>(`/graph${qs ? `?${qs}` : ""}`);
  },
  graphNode: (entityId: string) => request<GraphNodeDetailOut>(`/graph/nodes/${entityId}`),
  conceptExplain: (entityId: string, lang: string) =>
    request<ConceptExplainOut | null>(`/graph/nodes/${entityId}/explain?lang=${lang}`),
  makeConceptExplain: (entityId: string, lang: string) =>
    request<ConceptExplainOut>(`/graph/nodes/${entityId}/explain?lang=${lang}`, { method: "POST" }),

  // --- 승인 큐 ---
  listMerges: () => request<MergeSuggestionOut[]>("/suggestions/merges"),
  approveMerge: (id: string) => request<void>(`/suggestions/merges/${id}/approve`, { method: "POST" }),
  rejectMerge: (id: string) => request<void>(`/suggestions/merges/${id}/reject`, { method: "POST" }),
  listRelationReviews: () => request<RelationReviewOut[]>("/suggestions/relations"),
  resolveRelation: (id: string, action: "keep" | "flip" | "delete") =>
    request<{ id: string; action: string }>(`/suggestions/relations/${id}`, {
      method: "POST",
      body: JSON.stringify({ action }),
    }),
  // --- 할 일·마일스톤·학습 보조 ---
  tasks: () => request<Task[]>("/tasks"),
  createTask: (body: TaskInput) => request<Task>("/tasks", { method: "POST", body: JSON.stringify(body) }),
  updateTask: (id: string, body: TaskInput) =>
    request<Task>(`/tasks/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteTask: (id: string) => request<void>(`/tasks/${id}`, { method: "DELETE" }),
  milestones: () => request<Milestone[]>("/milestones"),
  createMilestone: (body: Partial<Milestone>) =>
    request<Milestone>("/milestones", { method: "POST", body: JSON.stringify(body) }),
  updateMilestone: (id: string, body: Partial<Milestone>) =>
    request<Milestone>(`/milestones/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteMilestone: (id: string) => request<void>(`/milestones/${id}`, { method: "DELETE" }),
  suggestions: () => request<PlanSuggestion[]>("/planning/suggestions?status=pending"),
  applySuggestion: (id: string) => request<PlanSuggestion>(`/planning/suggestions/${id}/apply`, { method: "POST" }),
  dismissSuggestion: (id: string) => request<PlanSuggestion>(`/planning/suggestions/${id}/dismiss`, { method: "POST" }),
  // 시험까지 날짜별 공부 계획을 제안으로(P0-2, 코드가 짬 — LLM 없음). 할 일은 제안을 승인해야 생긴다
  examPlan: (milestoneId: string) =>
    request<PlanSuggestion>(`/planning/milestones/${milestoneId}/plan?tz=${encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone)}`, { method: "POST" }),
  learningAssist: (days = 35) =>
    request<LearningAssist>(
      `/planning/learning?days=${days}&tz=${encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone)}`,
    ),
  bulkApproveMerges: (ids: string[]) =>
    request<{ approved: string[]; skipped: string[] }>("/suggestions/merges/bulk-approve", {
      method: "POST",
      body: JSON.stringify({ ids }),
    }),
};
