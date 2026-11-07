// 영어 사전 — 키는 한국어 원문 그대로. 영역별 파일로 나눠 여러 사람이 동시에 고쳐도 겹치지 않게 한다.
import { AUTH } from "./auth";
import { COMMON } from "./common";
import { LEARN } from "./learn";
import { NOTEBOOK } from "./notebook";
import { SHELL } from "./shell";
import { TASKS } from "./tasks";

export const EN: Record<string, string> = { ...COMMON, ...AUTH, ...LEARN, ...NOTEBOOK, ...TASKS, ...SHELL };
