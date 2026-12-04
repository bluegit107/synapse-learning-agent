# 프론트엔드 배포 이미지 — Next.js standalone 출력.
# NEXT_PUBLIC_* 값은 빌드 시점에 번들에 박힌다. 브라우저가 백엔드를 부를 주소이므로
# "브라우저 기준" 주소여야 한다(컨테이너 이름 backend:8000이 아니라 localhost:8000).
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG NEXT_PUBLIC_API_BASE=http://localhost:8000
# 개인정보 처리 안내의 문의처 — 비우면 화면이 '이용 코드를 받은 관리자에게'로 안내한다
ARG NEXT_PUBLIC_OPERATOR_CONTACT=
ENV NEXT_PUBLIC_API_BASE=$NEXT_PUBLIC_API_BASE NEXT_PUBLIC_OPERATOR_CONTACT=$NEXT_PUBLIC_OPERATOR_CONTACT NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM node:22-alpine
WORKDIR /app
ENV NODE_ENV=production PORT=3001 HOSTNAME=0.0.0.0 NEXT_TELEMETRY_DISABLED=1
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
COPY --from=build /app/public ./public
EXPOSE 3001
CMD ["node", "server.js"]
