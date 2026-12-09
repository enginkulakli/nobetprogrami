import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { APP_SEMVER, APP_BUILD_DATE, APP_COMMIT, APP_VERSION } from "@/generatedVersion";
import { AlertTriangle } from "lucide-react";

/**
 * Sitenin sol alt köşesinde sürekli görünür uygulama sürümü bileşeni.
 * Gerçek frontend derleme bilgisini gösterir ve backend `/api/version` ile uyumu doğrular.
 */
export function VersionBadge({ floating = false }) {
  const [backendInfo, setBackendInfo] = useState(null);

  useEffect(() => {
    let active = true;
    api.get("/version")
      .then((r) => {
        if (active) setBackendInfo(r.data);
      })
      .catch(() => {
        // Offline veya ilk yüklemede sessiz kal
      });
    return () => {
      active = false;
    };
  }, []);

  const mismatch = backendInfo?.version && backendInfo.version !== APP_SEMVER;
  const label = APP_VERSION || `v${APP_SEMVER} | Derleme: ${APP_BUILD_DATE} | Commit: ${APP_COMMIT}`;

  const baseClass = floating
    ? "fixed bottom-2 left-2 z-50 no-print rounded-md border border-border bg-card/95 backdrop-blur px-2.5 py-1 text-[11px] font-mono text-muted-foreground shadow-sm"
    : "no-print rounded-md border border-border bg-secondary/60 px-2.5 py-1.5 text-[11px] font-mono text-muted-foreground leading-snug";

  return (
    <div className={baseClass} data-testid="app-version-badge" title={backendInfo ? `Backend: v${backendInfo.version} (${backendInfo.engine || "api"})` : label}>
      <div className="font-semibold text-foreground/90">{label}</div>
      {mismatch && (
        <div className="mt-0.5 flex items-center gap-1 text-[10px] text-amber-700 font-sans" data-testid="version-mismatch-warning">
          <AlertTriangle className="w-3 h-3 shrink-0" />
          <span>Backend v{backendInfo.version} — sayfayı yenileyin</span>
        </div>
      )}
    </div>
  );
}
