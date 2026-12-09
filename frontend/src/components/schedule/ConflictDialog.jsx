import { useEffect, useState } from "react";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Badge } from "@/components/ui/badge";
import { RefreshCw } from "lucide-react";
import { trDayShort } from "@/lib/api";

const DURUM = {
  yillik_izin: { label: "Yıllık İzin (Yoksayılamaz)", cls: "bg-red-100 text-red-800 border-red-200" },
  nobet_istemiyor: { label: "Nöbet İstemiyor", cls: "bg-amber-100 text-amber-800 border-amber-200" },
  nobet_istiyor: { label: "Nöbet İstiyor", cls: "bg-emerald-100 text-emerald-800 border-emerald-200" },
};

export function ConflictDialog({ open, onClose, conflicts, errors, onRegenerate, loading, hint }) {
  const [selected, setSelected] = useState([]);
  useEffect(() => { if (open) setSelected([]); }, [open]);

  const toggle = (id) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-2xl" data-testid="conflict-dialog">
        <DialogHeader>
          <DialogTitle className="font-heading">Çakışan Tercihler</DialogTitle>
          <DialogDescription>
            {errors.length} sorun tespit edildi. Yıllık izinler kesinlikle yoksayılamaz; yalnızca esnetilebilir nöbet tercihleri seçilebilir.
          </DialogDescription>
        </DialogHeader>

        {hint && (
          <div className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-md p-3" data-testid="conflict-hint">{hint}</div>
        )}

        {conflicts.length === 0 ? (
          <div className="text-sm text-muted-foreground p-4 rounded-md bg-secondary" data-testid="conflict-empty">
            Sorunlu günlerde esnetilebilir tercih bulunamadı. Personel sayısı, yıllık izin tarihleri veya kural limitleri çakışıyor olabilir.
          </div>
        ) : (
          <div className="max-h-80 overflow-y-auto divide-y divide-border rounded-md border border-border">
            {conflicts.map((c) => {
              const isAnnualLeave = c.durum === "yillik_izin";
              return (
                <label
                  key={c.id}
                  className={`flex items-center gap-3 px-3 py-2.5 ${isAnnualLeave ? "opacity-75 cursor-not-allowed bg-red-50/40" : "hover:bg-secondary cursor-pointer"}`}
                  data-testid={`conflict-row-${c.id}`}
                >
                  <Checkbox
                    checked={selected.includes(c.id)}
                    disabled={isAnnualLeave}
                    onCheckedChange={() => !isAnnualLeave && toggle(c.id)}
                    data-testid={`conflict-check-${c.id}`}
                  />
                  <span className="font-mono text-xs w-28">{c.tarih} <span className="text-muted-foreground">{trDayShort(c.tarih)}</span></span>
                  <span className="flex-1 text-sm font-medium">{c.ad_soyad}</span>
                  <Badge variant="outline" className={(DURUM[c.durum] || { cls: "bg-muted text-foreground border-border" }).cls}>
                    {(DURUM[c.durum] || { label: c.durum || "İstek" }).label}
                  </Badge>
                </label>
              );
            })}
          </div>
        )}

        <DialogFooter className="gap-2 sm:gap-0">
          <Button variant="outline" onClick={onClose} data-testid="conflict-close-btn">Kapat</Button>
          <Button disabled={loading || selected.length === 0} onClick={() => onRegenerate({ ignore_leave_ids: selected })} data-testid="conflict-regenerate-btn">
            <RefreshCw className="w-4 h-4 mr-2" /> Seçili Tercihleri Yoksay ve Oluştur ({selected.length})
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
