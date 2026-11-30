// src/shared/api/client.ts와 같은 관례 - 읽고 없으면 안전한 기본값.
export function resolveMapStyleUrl(): string {
  const configured = import.meta.env.VITE_MAP_STYLE_URL;
  if (configured) return configured;
  return "/map/gonny-style.json";
}
