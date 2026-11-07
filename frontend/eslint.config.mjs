import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    rules: {
      // 이 룰은 "마운트 시 fetch" 패턴(이 앱의 모든 목록/상세 페이지가 쓰는 표준 형태) 자체를
      // 위반으로 잡는다 — React Compiler 도입을 전제로 한 룰이라, SWR/React Query 같은 데이터
      // 페칭 라이브러리 없이 useEffect로 직접 fetch하는 코드베이스에는 맞지 않는다. 세부 UI/UX가
      // 추후 바뀔 MVP 단계에서 그 라이브러리 도입은 별도 작업으로 미룬다.
      "react-hooks/set-state-in-effect": "off",
    },
  },
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
  ]),
]);

export default eslintConfig;
