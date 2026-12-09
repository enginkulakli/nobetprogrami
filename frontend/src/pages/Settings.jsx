import { useEffect, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useTheme } from "@/lib/theme";
import { api, formatApiError } from "@/lib/api";
import { toast } from "sonner";
import { Palette, Database, SlidersHorizontal } from "lucide-react";
import { TemplatesCard } from "@/components/TemplatesCard";
import { HolidaysCard } from "@/components/HolidaysCard";
import { DriverTargetsCard } from "@/components/DriverTargetsCard";

export default function Settings() {
  const { theme, setTheme } = useTheme();
  const [schedulerGap, setSchedulerGap] = useState(4);
  const [maxGunAsiri, setMaxGunAsiri] = useState(3);
  const [savingRules, setSavingRules] = useState(false);

  const loadSchedulerSettings = async () => {
    try {
      const r = await api.get("/scheduler-settings");
      setSchedulerGap(Number(r.data.saglikci_max_nobet_araligi ?? 4));
      setMaxGunAsiri(Number(r.data.max_gun_asiri ?? 3));
    } catch (e) {
      toast.error("Nöbet ayarları okunamadı: " + formatApiError(e));
    }
  };

  useEffect(() => {
    loadSchedulerSettings();
  }, []);

  const saveSchedulerSettings = async () => {
    const gapVal = Number(schedulerGap);
    const gaVal = Number(maxGunAsiri);
    if (!Number.isFinite(gapVal) || gapVal < 1) {
      toast.error("Maksimum dinlenme süresi en az 1 gün olmalıdır");
      return;
    }
    if (!Number.isFinite(gaVal) || gaVal < 0) {
      toast.error("Aylık maksimum gün aşırı nöbet sayısı 0 veya daha büyük olmalıdır");
      return;
    }
    setSavingRules(true);
    try {
      const r = await api.patch("/scheduler-settings", {
        saglikci_max_nobet_araligi: gapVal,
        max_gun_asiri: gaVal,
      });
      setSchedulerGap(Number(r.data.saglikci_max_nobet_araligi ?? gapVal));
      setMaxGunAsiri(Number(r.data.max_gun_asiri ?? gaVal));
      toast.success("Nöbet kuralları güncellendi (mevcut listeler değiştirilmedi)");
    } catch (e) {
      toast.error("Kaydedilemedi: " + formatApiError(e));
    } finally {
      setSavingRules(false);
    }
  };

  const seedDemo = async () => {
    try {
      const r = await api.post("/seed/demo");
      if (r.data.seeded) toast.success("Demo personel eklendi");
      else toast.info(`Zaten ${r.data.existing} personel mevcut`);
    } catch (e) {
      toast.error("Hata: " + formatApiError(e));
    }
  };

  return (
    <div className="space-y-6" data-testid="settings-page">
      <div>
        <div className="text-xs font-bold uppercase tracking-[0.2em] text-muted-foreground">Ayarlar</div>
        <h1 className="font-heading text-3xl sm:text-4xl font-extrabold tracking-tight mt-1">Uygulama Ayarları</h1>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 font-heading"><Palette className="w-5 h-5" /> Tema</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-sm text-muted-foreground">İki tema arasında geçiş yapabilirsiniz. Tercih tarayıcınıza kaydedilir.</p>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <button
              onClick={() => setTheme("light")}
              data-testid="theme-light-btn"
              className={`text-left rounded-lg border p-4 transition-colors duration-200 ${theme === "light" ? "border-primary ring-2 ring-primary/30 bg-secondary" : "border-border hover:bg-secondary"}`}
            >
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded-md" style={{ background: "hsl(222 47% 11%)" }} />
                <div>
                  <div className="font-semibold">Modern Tema</div>
                  <div className="text-xs text-muted-foreground">Beyaz + Lacivert</div>
                </div>
              </div>
            </button>
            <button
              onClick={() => setTheme("emergency")}
              data-testid="theme-emergency-btn"
              className={`text-left rounded-lg border p-4 transition-colors duration-200 ${theme === "emergency" ? "border-primary ring-2 ring-primary/30 bg-secondary" : "border-border hover:bg-secondary"}`}
            >
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded-md" style={{ background: "hsl(346 87% 43%)" }} />
                <div>
                  <div className="font-semibold">Acil Teması</div>
                  <div className="text-xs text-muted-foreground">Sağlık / Acil Kırmızı</div>
                </div>
              </div>
            </button>
          </div>
        </CardContent>
      </Card>

      <Card data-testid="scheduler-settings-card">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 font-heading"><SlidersHorizontal className="w-5 h-5" /> Nöbet Algoritma Ayarları</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 items-end">
            <div>
              <Label htmlFor="saglikci-max-gap">
                24s nöbet sonrası maksimum dinlenme süresi (gün) — <span className="font-mono text-primary">{Number(schedulerGap || 0) * 24} saat</span>
              </Label>
              <Input
                id="saglikci-max-gap"
                type="number"
                min={1}
                max={15}
                value={schedulerGap}
                onChange={(e) => setSchedulerGap(e.target.value)}
                className="mt-1"
                data-testid="saglikci-max-gap-input"
              />
            </div>
            <div>
              <Label htmlFor="max-gun-asiri">Aylık maksimum gün aşırı nöbet sayısı</Label>
              <Input
                id="max-gun-asiri"
                type="number"
                min={0}
                max={15}
                value={maxGunAsiri}
                onChange={(e) => setMaxGunAsiri(e.target.value)}
                className="mt-1"
                data-testid="max-gun-asiri-input"
              />
            </div>
          </div>

          <div className="flex items-center gap-3">
            <Button onClick={saveSchedulerSettings} disabled={savingRules} data-testid="saglikci-max-gap-save-btn">
              {savingRules ? "Kaydediliyor..." : "Ayarları Kaydet"}
            </Button>
            <span className="text-xs text-muted-foreground">
              Değişiklikler istasyon bazında saklanır; mevcut kayıtlı listeleri otomatik değiştirmez.
            </span>
          </div>

          <div className="rounded-md bg-secondary/60 p-3 text-xs text-muted-foreground space-y-1">
            <div><strong>Sabit kurallar:</strong> Mesai başlangıcı daima <strong>09:00</strong>&apos;dır (24s: 09:00–09:00, Gündüz: 09:00–21:00, Gece: 21:00–09:00).</div>
            <div><strong>Minimum dinlenme:</strong> 24s nöbet sonrası en az <strong>24 saat</strong> (1 tam gün), 12s sürücü nöbetleri arası en az <strong>12 saat</strong> zorunludur.</div>
            <div><strong>Yıllık izin:</strong> İzin dönemleri normal maksimum dinlenme aralığı hesabından ayrı değerlendirilir.</div>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 font-heading"><Database className="w-5 h-5" /> Veri</CardTitle>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-muted-foreground mb-3">Test için demo personel yüklenebilir (yalnızca personel listesi boş ise).</p>
          <Button onClick={seedDemo} variant="outline" data-testid="settings-seed-btn">Demo Personel Yükle</Button>
        </CardContent>
      </Card>

      <DriverTargetsCard />
      <TemplatesCard />
      <HolidaysCard />
    </div>
  );
}
