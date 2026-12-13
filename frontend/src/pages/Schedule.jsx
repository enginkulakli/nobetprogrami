import { useEffect, useMemo, useRef, useState } from "react";
import {
  api,
  MONTHS_TR,
  DAYS_TR,
  downloadFile,
  formatApiError,
  getContrastTextColor,
  getYearOptions,
} from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from "@/components/ui/dialog";
import { toast } from "sonner";
import {
  Sparkles,
  FileSpreadsheet,
  FileText,
  Pencil,
  AlertTriangle,
  Printer,
  Flag,
  LayoutTemplate,
  IdCard,
  Info,
  CheckCircle2,
  XCircle,
  ArrowLeftRight,
  Star,
  Clock,
  Lightbulb,
  Trash2,
} from "lucide-react";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { PersonnelCardDialog } from "@/components/schedule/PersonnelCardDialog";
import { Badge } from "@/components/ui/badge";
import { ConflictDialog } from "@/components/schedule/ConflictDialog";
import { CarryoverCard } from "@/components/schedule/CarryoverCard";
import { useTemplates, applyTemplate } from "@/components/TemplatesCard";

// Zorunlu sütun sıralaması (soldan sağa): Paramedik, ATT, Gündüz Sürücü, Gece Sürücü, 24 Saat Sürücü
const SLOTS = [
  { key: "saglikci_1", label: "Paramedik" },
  { key: "saglikci_2", label: "ATT" },
  { key: "surucu_gunduz", label: "Gündüz Sürücü (09:00-21:00)" },
  { key: "surucu_gece", label: "Gece Sürücü (21:00-09:00)" },
  { key: "surucu_24", label: "24 Saat Sürücü (09:00-09:00)" },
];

const SLOT_KEY_SET = new Set(SLOTS.map((s) => s.key));

const SOLVER_BADGES = {
  optimal: { label: "Optimal Çözüm", cls: "bg-emerald-100 text-emerald-800 border-emerald-200" },
  feasible: { label: "Geçerli Çözüm", cls: "bg-sky-100 text-sky-800 border-sky-200" },
  infeasible: { label: "Çözümsüz", cls: "bg-red-100 text-red-800 border-red-200" },
  timeout: { label: "Zaman Aşımı", cls: "bg-amber-100 text-amber-800 border-amber-200" },
};

export default function Schedule() {
  const [personnel, setPersonnel] = useState([]);
  const [yil, setYil] = useState(new Date().getFullYear());
  const [ay, setAy] = useState(new Date().getMonth() + 1);
  const [schedule, setSchedule] = useState(null);
  const [draftBaseline, setDraftBaseline] = useState(null);
  const [busy, setBusy] = useState(false);
  const monthLoad = useRef(0);
  const candidateLoad = useRef(0);
  const draftMode = draftBaseline !== null;
  const [errors, setErrors] = useState([]);
  const [warnings, setWarnings] = useState([]);
  const [diagnostics, setDiagnostics] = useState([]);
  const [alternatives, setAlternatives] = useState([]);
  const [solverStatus, setSolverStatus] = useState(null);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState(null);
  const [holidays, setHolidays] = useState({});
  const [conflicts, setConflicts] = useState([]);
  const [hint, setHint] = useState(null);
  const [conflictOpen, setConflictOpen] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [tplId, setTplId] = useState("");
  const [selectedPersonId, setSelectedPersonId] = useState("__none__");
  const [cellViolations, setCellViolations] = useState({});
  const [generalViolations, setGeneralViolations] = useState([]);
  const [cardOpen, setCardOpen] = useState(false);
  const [candidates, setCandidates] = useState(null);
  const { templates } = useTemplates();

  const yearOptions = useMemo(() => getYearOptions(yil), [yil]);
  const pmap = useMemo(() => Object.fromEntries(personnel.map((p) => [p.id, p])), [personnel]);
  const selectedPid = selectedPersonId === "__none__" ? null : selectedPersonId;

  const selectablePersonnel = useMemo(() => {
    if (!schedule?.assignments) return [];
    const ids = new Set(schedule.assignments.map((a) => a.personel_id));
    return personnel
      .filter((p) => ids.has(p.id))
      .sort((a, b) => a.ad_soyad.localeCompare(b.ad_soyad, "tr"));
  }, [personnel, schedule]);

  const loadPersonnel = () => api.get("/personnel").then((r) => setPersonnel(r.data));
  useEffect(() => { loadPersonnel(); }, []);
  useEffect(() => {
    api.get(`/holidays/${yil}`).then((r) => setHolidays(Object.fromEntries(r.data.map((h) => [h.tarih, h.ad]))));
  }, [yil]);

  const applyViolationsList = (list) => {
    const cellMap = {};
    const general = [];
    for (const v of list || []) {
      if (SLOT_KEY_SET.has(v.slot)) {
        const k = `${v.tarih}|${v.slot}`;
        if (!cellMap[k] || v.tur === "hard") cellMap[k] = v;
      } else {
        general.push(v);
      }
    }
    setCellViolations(cellMap);
    setGeneralViolations(general);
  };

  const loadViolations = async () => {
    const r = await api.get(`/schedule/${yil}/${ay}/violations`);
    applyViolationsList(r.data.violations || []);
  };

  const loadSchedule = async () => {
    const request = ++monthLoad.current;
    try {
      const r = await api.get(`/schedule/${yil}/${ay}`);
      if (monthLoad.current !== request) return;
      const saved = r.data.exists && Array.isArray(r.data.gunler) ? r.data : null;
      setSchedule(saved);
      setErrors([]);
      setWarnings([]);
      setDiagnostics([]);
      setAlternatives([]);
      setConflicts([]);
      setHint(null);
      setSolverStatus(saved?.solver_status || null);
      applyViolationsList([]);
      if (saved) {
        try {
          const v = await api.get(`/schedule/${yil}/${ay}/violations`);
          if (monthLoad.current === request) applyViolationsList(v.data.violations || []);
        } catch {
          // A warning request cannot make a readable saved list disappear.
        }
      }
    } catch (e) {
      if (monthLoad.current === request) toast.error("Kayıtlı liste açılamadı: " + formatApiError(e));
    }
  };

  useEffect(() => {
    setSchedule(null);
    loadSchedule();
    return () => { monthLoad.current += 1; };
  }, [yil, ay]);
  useEffect(() => {
    if (!draftMode) return;
    const warn = (event) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [draftMode]);

  useEffect(() => {
    if (selectedPid && !selectablePersonnel.some((p) => p.id === selectedPid)) {
      setSelectedPersonId("__none__");
    }
  }, [selectedPid, selectablePersonnel]);

  const draftPayload = (doc) => ({
    yil: doc.yil,
    ay: doc.ay,
    istasyon_id: doc.istasyon_id,
    gunler: doc.gunler,
    yoksayilan_istekler: doc.yoksayilan_istekler || [],
  });

  const generate = async (extra = {}) => {
    if (busy || loading) return;
    if (draftMode && !window.confirm("Kaydedilmemiş önizleme yeniden oluşturulsun mu?")) return;
    monthLoad.current += 1;
    setLoading(true);
    setConflictOpen(false);
    try {
      const r = await api.post("/schedule/preview", { ...extra, yil, ay });
      const data = r.data || {};
      setSolverStatus(data.solver_status || null);
      setErrors(data.errors || []);
      setWarnings(data.warnings || []);
      setDiagnostics(data.diagnostics || []);
      setAlternatives(data.alternatives || []);
      setConflicts(data.conflicts || []);
      setHint(data.ipucu || null);
      if (!data.baseline || !Array.isArray(data.schedule?.gunler)) {
        throw new Error("Düzenlenebilir önizleme alınamadı.");
      }
      const doc = data.schedule;
      setDraftBaseline(data.baseline);
      setSchedule(doc);
      applyViolationsList([]);
      try {
        const v = await api.post("/schedule/draft/validate", draftPayload(doc));
        applyViolationsList(v.data.violations);
      } catch {
        toast.warning("Önizleme hazır; uygunluk uyarıları şu an alınamadı.");
      }
      if (data.success) {
        toast.success("Önizleme hazır. Henüz kaydedilmedi.");
      } else {
        toast.warning("Otomatik sonuç tamamlanamadı. Önizlemeyi elle düzenleyebilirsiniz.");
      }
    } catch (e) {
      toast.error("Oluşturulamadı: " + formatApiError(e));
    } finally {
      setLoading(false);
    }
  };

  const saveDraft = async () => {
    if (!draftMode || !schedule || busy || loading) return;
    if (draftBaseline.exists && !window.confirm("Bu istasyonun bu ay için kayıtlı listesi değiştirilecek. Kaydedilsin mi?")) return;
    setBusy(true);
    try {
      const { data } = await api.post("/schedule/draft/save", {
        ...draftPayload(schedule),
        baseline: draftBaseline,
        replace_existing: draftBaseline.exists,
      });
      setSchedule({ exists: true, ...data.schedule });
      setDraftBaseline(null);
      setSolverStatus(null);
      setErrors([]);
      setWarnings([]);
      setAlternatives([]);
      setConflicts([]);
      setHint(null);
      applyViolationsList(data.violations);
      setRefreshKey((k) => k + 1);
      if (data.valid) toast.success("Nöbet listesi kaydedildi.");
      else toast.warning("Nöbet listesi uyarılarıyla kaydedildi. Daha sonra düzeltebilirsiniz.");
    } catch (e) {
      toast.error("Önizleme kaydedilemedi: " + formatApiError(e));
    } finally {
      setBusy(false);
    }
  };

  const discardDraft = async () => {
    if (!draftMode || busy || loading || !window.confirm("Kaydedilmemiş önizleme kapatılsın mı?")) return;
    setBusy(true);
    setEditing(null);
    setDraftBaseline(null);
    setSchedule(null);
    try {
      await loadSchedule();
    } finally {
      setBusy(false);
    }
  };

  const doApplyTemplate = async () => {
    if (!tplId || draftMode || loading || busy) return;
    try {
      await applyTemplate(tplId, yil, ay);
      loadPersonnel();
    } catch (e) {
      toast.error("Şablon uygulanamadı: " + formatApiError(e));
    }
  };

  const openEdit = (tarih, slot, currentPid, swap = false) => {
    if (busy || loading) return;
    const request = ++candidateLoad.current;
    setEditing({ tarih, slot, currentPid, swap });
    setCandidates(null);
    api.post(draftMode ? "/schedule/draft/candidates" : "/schedule/candidates", {
      ...(draftMode ? draftPayload(schedule) : { yil, ay }), tarih, slot,
    })
      .then((r) => { if (request === candidateLoad.current) setCandidates(r.data.adaylar || []); })
      .catch((e) => {
        if (request !== candidateLoad.current) return;
        setCandidates([]);
        toast.error("Personel seçenekleri alınamadı: " + formatApiError(e));
      });
  };

  const applyEdit = async (newPid) => {
    if (!editing || busy || loading) return;
    setBusy(true);
    try {
      if (draftMode) {
        const changed = {
          ...schedule,
          gunler: schedule.gunler.map((day) => day.tarih === editing.tarih
            ? { ...day, [editing.slot]: newPid || null } : day),
        };
        const { data } = await api.post("/schedule/draft/validate", draftPayload(changed));
        setSchedule(data.schedule);
        setSolverStatus(null);
        setErrors([]);
        setWarnings([]);
        setAlternatives([]);
        applyViolationsList(data.violations);
        setEditing(null);
        return;
      }
      const res = await api.post("/schedule/manual", {
        yil,
        ay,
        tarih: editing.tarih,
        slot: editing.slot,
        personel_id: newPid || null,
      });
      if (res.data?.schedule) {
        setSchedule({ exists: true, ...res.data.schedule });
      }
      if (res.data?.violations) {
        applyViolationsList(res.data.violations);
      } else {
        await loadViolations();
      }
      if (res.data?.valid) {
        toast.success("Atama kaydedildi (kurallara uygun)");
      } else {
        toast.warning("Taslak atama kaydedildi — kural ihlalleri işaretlendi");
      }
      setEditing(null);
    } catch (e) {
      toast.error("Atama değiştirilemedi: " + formatApiError(e));
    } finally {
      setBusy(false);
    }
  };

  const exportExcel = async () => {
    try {
      await downloadFile(`/schedule/${yil}/${ay}/export/excel`, `nobet_${yil}_${String(ay).padStart(2, "0")}.xlsx`);
    } catch (e) {
      toast.error(formatApiError(e));
    }
  };

  const exportPdf = async () => {
    try {
      await downloadFile(`/schedule/${yil}/${ay}/export/pdf`, `nobet_${yil}_${String(ay).padStart(2, "0")}.pdf`);
    } catch (e) {
      toast.error(formatApiError(e));
    }
  };

  const deleteSchedule = async () => {
    if (!schedule || draftMode || busy || loading) return;
    if (!window.confirm("Bu ayın tüm nöbet listesini silmek istediğinize emin misiniz?")) return;
    try {
      await api.delete("/schedule", { params: { yil, ay } });
      setSchedule(null);
      setErrors([]);
      setWarnings([]);
      setDiagnostics([]);
      setAlternatives([]);
      setSolverStatus(null);
      applyViolationsList([]);
      setConflicts([]);
      setHint(null);
      toast.success("Nöbet listesi tamamen silindi");
      setRefreshKey((k) => k + 1);
    } catch (e) {
      toast.error("Silinemedi: " + formatApiError(e));
    }
  };

  const hardViolationsCount = useMemo(() => {
    const cellHard = Object.values(cellViolations).filter((v) => v.tur === "hard").length;
    const genHard = generalViolations.filter((v) => v.tur === "hard").length;
    return cellHard + genHard;
  }, [cellViolations, generalViolations]);

  const badge = solverStatus ? SOLVER_BADGES[solverStatus] : null;

  return (
    <TooltipProvider delayDuration={150}>
      <div className="space-y-6" data-testid="schedule-page">
        <div className="flex flex-col md:flex-row md:items-end justify-between gap-4 no-print">
          <div>
            <div className="text-xs font-bold uppercase tracking-[0.2em] text-muted-foreground">Aylık Nöbet Planı</div>
            <div className="flex items-center gap-3 mt-1">
              <h1 className="font-heading text-3xl sm:text-4xl font-extrabold tracking-tight">Nöbet Listesi</h1>
              {badge && hardViolationsCount === 0 && (
                <Badge variant="outline" className={badge.cls} data-testid="solver-status-badge">
                  {badge.label}
                </Badge>
              )}
              {schedule && hardViolationsCount > 0 && (
                <Badge variant="outline" className="bg-red-100 text-red-800 border-red-200" data-testid="draft-violation-badge">
                  <AlertTriangle className="w-3 h-3 mr-1" /> {hardViolationsCount} Kural İhlali{draftMode ? " (Önizleme)" : ""}
                </Badge>
              )}
            </div>
          </div>

          <div className="flex flex-wrap items-end gap-2">
            <div>
              <div className="text-xs font-semibold text-muted-foreground mb-1">Yıl</div>
              <Select disabled={draftMode || loading || busy} value={String(yil)} onValueChange={(v) => setYil(Number(v))}>
                <SelectTrigger className="w-24" data-testid="schedule-year"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {yearOptions.map((y) => <SelectItem key={y} value={String(y)}>{y}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <div className="text-xs font-semibold text-muted-foreground mb-1">Ay</div>
              <Select disabled={draftMode || loading || busy} value={String(ay)} onValueChange={(v) => setAy(Number(v))}>
                <SelectTrigger className="w-36" data-testid="schedule-month"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {MONTHS_TR.map((m, i) => <SelectItem key={i} value={String(i + 1)}>{m}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            {!draftMode && templates.length > 0 && (
              <div>
                <div className="text-xs font-semibold text-muted-foreground mb-1">Şablon</div>
                <div className="flex gap-1">
                  <Select value={tplId} onValueChange={setTplId}>
                    <SelectTrigger className="w-40" data-testid="schedule-template-select"><SelectValue placeholder="Şablon seç" /></SelectTrigger>
                    <SelectContent>
                      {templates.map((t) => <SelectItem key={t.id} value={t.id}>{t.ad}</SelectItem>)}
                    </SelectContent>
                  </Select>
                  <Button variant="outline" onClick={doApplyTemplate} disabled={!tplId} data-testid="schedule-template-apply-btn" title="Şablonu bu aya uygula">
                    <LayoutTemplate className="w-4 h-4" />
                  </Button>
                </div>
              </div>
            )}
            {schedule && (
              <div>
                <div className="text-xs font-semibold text-muted-foreground mb-1">Kişi Seç</div>
                <Select value={selectedPersonId} onValueChange={setSelectedPersonId}>
                  <SelectTrigger className="w-52" data-testid="schedule-person-select-trigger">
                    <SelectValue placeholder="Kişi seç" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__none__">Tümünü Göster (Vurgu Yok)</SelectItem>
                    {selectablePersonnel.map((p) => (
                      <SelectItem key={p.id} value={p.id}>{p.ad_soyad}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            )}
            <Button onClick={() => generate()} disabled={loading || busy} data-testid="generate-btn">
              <Sparkles className="w-4 h-4 mr-2" /> {loading ? "Optimize Ediliyor..." : "Oluştur"}
            </Button>
            {draftMode && (
              <>
                <Button onClick={saveDraft} disabled={busy || loading} data-testid="save-preview-btn">Kaydet</Button>
                <Button variant="outline" onClick={discardDraft} disabled={busy || loading} data-testid="discard-preview-btn">Vazgeç</Button>
              </>
            )}
            {schedule && !draftMode && (
              <>
                <Button variant="outline" onClick={exportExcel} data-testid="export-excel-btn"><FileSpreadsheet className="w-4 h-4 mr-2" />Excel</Button>
                <Button variant="outline" onClick={exportPdf} data-testid="export-pdf-btn"><FileText className="w-4 h-4 mr-2" />PDF</Button>
                <Button variant="outline" onClick={() => window.print()} data-testid="print-btn"><Printer className="w-4 h-4 mr-2" />Yazdır</Button>
                <Button variant="outline" onClick={() => setCardOpen(true)} data-testid="personnel-card-btn"><IdCard className="w-4 h-4 mr-2" />Personel Kartı</Button>
                <Button variant="destructive" onClick={deleteSchedule} data-testid="delete-schedule-btn">
                  <Trash2 className="w-4 h-4 mr-1.5" /> Sil
                </Button>
              </>
            )}
          </div>
        </div>

        {draftMode && (
          <div role="status" className="rounded-md border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-950" data-testid="schedule-preview-banner">
            Önizleme, henüz kaydedilmedi. Hücreleri düzenleyebilir veya boş bırakabilirsiniz.
            Eksikler ve kural ihlalleri kaydetmeyi engellemez. Sayfadan ayrılırsanız kaydedilmemiş değişiklikler kaybolur.
          </div>
        )}

        {/* Çözümsüzlük / Zaman Aşımı ve Doğrulanmış Çözüm Alternatifleri Kartı */}
        {(errors.length > 0 || solverStatus === "infeasible" || solverStatus === "timeout") && (
          <Card className={solverStatus === "timeout" ? "border-amber-300 bg-amber-50 no-print" : "border-red-300 bg-red-50 no-print"} data-testid="generation-errors-card">
            <CardContent className="p-4 space-y-3">
              <div className="flex items-start gap-3">
                {solverStatus === "timeout"
                  ? <Clock className="w-5 h-5 text-amber-700 mt-0.5 shrink-0" />
                  : <AlertTriangle className="w-5 h-5 text-red-700 mt-0.5 shrink-0" />}
                <div className="flex-1 space-y-2">
                  <div className="font-semibold text-red-950">
                    {solverStatus === "timeout"
                      ? "Çözücü zaman aşımına uğradı (çözüm yok anlamına gelmez)"
                      : "Kesin kurallarla geçerli nöbet listesi oluşturulamadı"}
                  </div>
                  {hint && <p className="text-xs text-red-900/80">{hint}</p>}
                  <ul className="text-sm text-red-900 list-disc list-inside space-y-1 max-h-48 overflow-y-auto">
                    {errors.slice(0, 25).map((e, i) => <li key={i}>{e}</li>)}
                  </ul>
                </div>
              </div>

              {alternatives.length > 0 && (
                <div className="border-t border-red-200 pt-3 space-y-2" data-testid="solver-alternatives">
                  <div className="text-xs font-bold uppercase tracking-wider text-red-900 flex items-center gap-1.5">
                    <Lightbulb className="w-4 h-4" /> Doğrulanmış Çözüm Alternatifleri (Onayınızla Uygulanır)
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                    {alternatives.map((alt) => (
                      <div key={alt.id} className="rounded-md border border-red-200 bg-white/90 p-3 flex flex-col justify-between gap-2">
                        <div>
                          <div className="font-semibold text-sm text-foreground">{alt.baslik}</div>
                          <p className="text-xs text-muted-foreground mt-0.5">{alt.aciklama}</p>
                          {alt.etkilenen_kurallar?.length > 0 && (
                            <div className="text-[11px] text-amber-800 mt-1">
                              Etkilenen kural: {alt.etkilenen_kurallar.join(", ")}
                            </div>
                          )}
                        </div>
                        {alt.onerilen_parametreler && Object.keys(alt.onerilen_parametreler).length > 0 && (
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={loading || busy}
                            onClick={() => generate(alt.onerilen_parametreler)}
                            data-testid={`apply-alt-${alt.id}`}
                          >
                            Bu Alternatifle Yeniden Dene
                          </Button>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        )}

        {/* Genel / Aylık Doğrulama Uyarıları (İhlalli Taslak, Eksik Mesai, Fazla Mesai İstemeyen Uyarıları) */}
        {(generalViolations.length > 0 || warnings.length > 0) && (
          <Card className="border-amber-200 bg-amber-50/70 no-print" data-testid="general-violations-card">
            <CardContent className="p-4 space-y-2">
              <div className="text-xs font-bold uppercase tracking-wider text-amber-900 flex items-center gap-1.5">
                <Info className="w-4 h-4" /> Aylık Kural &amp; Mesai Bildirimleri ({generalViolations.length})
              </div>
              <ul className="text-xs space-y-1 max-h-40 overflow-y-auto">
                {generalViolations.map((v, i) => (
                  <li
                    key={`gv-${i}`}
                    className={
                      v.tur === "hard"
                        ? "text-red-700 font-semibold"
                        : v.tur === "soft"
                          ? "text-amber-800"
                          : "text-slate-700"
                    }
                  >
                    • [{v.tarih}] {v.mesaj}
                  </li>
                ))}
                {generalViolations.length === 0 && warnings.map((w, i) => (
                  <li key={`w-${i}`} className="text-amber-900">• {w}</li>
                ))}
              </ul>
            </CardContent>
          </Card>
        )}

        <CarryoverCard yil={yil} ay={ay} personnel={personnel.filter((p) => p.aktif)} pmap={pmap} refreshKey={refreshKey} />

        {!schedule ? (
          <Card>
            <CardContent className="p-8 text-center text-muted-foreground">
              Bu ay için nöbet listesi yok. "Oluştur" butonuna basın.
            </CardContent>
          </Card>
        ) : (
          <Card>
            <CardHeader className="no-print flex flex-row items-center justify-between">
              <CardTitle className="font-heading">{MONTHS_TR[ay - 1]} {yil}</CardTitle>
              <span className="text-xs text-muted-foreground">
                Tüm hücrelere tıklayarak kural engeli olmadan manuel atama veya boş bırakma yapabilirsiniz.
              </span>
            </CardHeader>
            <CardContent className="p-0">
              <div className="overflow-x-auto">
                <Table data-testid="schedule-table">
                  <TableHeader>
                    <TableRow>
                      <TableHead className="w-36">Tarih</TableHead>
                      <TableHead className="w-14">Gün</TableHead>
                      <TableHead>Paramedik</TableHead>
                      <TableHead>ATT</TableHead>
                      <TableHead>Gündüz Sürücü (09:00-21:00)</TableHead>
                      <TableHead>Gece Sürücü (21:00-09:00)</TableHead>
                      <TableHead>24 Saat Sürücü (09:00-09:00)</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {schedule.gunler.map((day) => {
                      const d = new Date(day.tarih + "T00:00:00");
                      const isWeekend = d.getDay() === 0 || d.getDay() === 6;
                      const holiday = holidays[day.tarih];
                      return (
                        <TableRow
                          key={day.tarih}
                          className={holiday ? "bg-red-50/70 dark:bg-red-950/20" : isWeekend ? "bg-secondary/50" : ""}
                          data-testid={`row-${day.tarih}`}
                        >
                          <TableCell className="font-mono text-xs">
                            <div className="flex items-center gap-1.5 whitespace-nowrap">
                              {day.tarih}
                              {holiday && (
                                <Tooltip>
                                  <TooltipTrigger asChild>
                                    <Badge variant="outline" className="bg-red-100 text-red-700 border-red-200 text-[10px] px-1.5 py-0 font-sans cursor-help" data-testid={`holiday-badge-${day.tarih}`}>
                                      <Flag className="w-2.5 h-2.5 mr-1" /> Tatil
                                    </Badge>
                                  </TooltipTrigger>
                                  <TooltipContent data-testid={`holiday-tooltip-${day.tarih}`}>{holiday}</TooltipContent>
                                </Tooltip>
                              )}
                            </div>
                          </TableCell>
                          <TableCell className="font-semibold text-xs">{DAYS_TR[(d.getDay() + 6) % 7]}</TableCell>
                          {SLOTS.map((s) => (
                            <SlotCell
                              key={s.key}
                              tarih={day.tarih}
                              slot={s}
                              personId={day[s.key]}
                              personName={pmap[day[s.key]]?.ad_soyad}
                              personColor={pmap[day[s.key]]?.renk}
                              selectedPersonId={selectedPid}
                              violation={cellViolations[`${day.tarih}|${s.key}`]}
                              onEdit={() => openEdit(day.tarih, s.key, day[s.key])}
                              onSwap={() => openEdit(day.tarih, s.key, day[s.key], true)}
                            />
                          ))}
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </div>
            </CardContent>
          </Card>
        )}

        <ConflictDialog
          open={conflictOpen}
          onClose={() => setConflictOpen(false)}
          conflicts={conflicts}
          errors={errors}
          hint={hint}
          loading={loading}
          onRegenerate={(extra) =>
            generate({
              ...extra,
              ignore_leave_ids: [...(schedule?.yoksayilan_istekler || []), ...(extra.ignore_leave_ids || [])],
            })
          }
        />

        <PersonnelCardDialog open={cardOpen} onClose={() => setCardOpen(false)} yil={yil} ay={ay} personnel={personnel.filter((p) => p.aktif)} />

        {/* Manuel Personel Seçim Ekranı — Tüm personeller gösterilir, yeşil/kırmızı renkli, tamamı seçilebilir */}
        <Dialog open={!!editing} onOpenChange={(o) => !o && setEditing(null)}>
          <DialogContent className="max-w-lg" data-testid="edit-slot-dialog">
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2">
                {editing?.swap && <ArrowLeftRight className="w-4 h-4 text-primary" />}
                {editing && SLOTS.find((s) => s.key === editing.slot)?.label} — {editing?.tarih}
              </DialogTitle>
            </DialogHeader>
            <div className="space-y-3">
              <div className="text-xs text-muted-foreground">
                Yeşil personeller tüm kurallara uygundur. Kırmızı personeller kural ihlali oluşturur ancak
                <strong> engellenmeden seçilebilir</strong>; son karar size aittir.
              </div>
              <div className="max-h-96 overflow-y-auto space-y-1.5 pr-1" data-testid="candidate-list">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => applyEdit(null)}
                  className="w-full text-left px-3 py-2.5 rounded-md border border-dashed border-border hover:bg-secondary text-sm font-semibold text-muted-foreground"
                  data-testid="clear-slot-btn"
                >
                  — Boş Bırak —
                </button>

                {candidates === null && (
                  <div className="text-xs text-muted-foreground px-3 py-2">Uygunluk ve çalışma saatleri hesaplanıyor...</div>
                )}

                {candidates?.map((c) => {
                  const isGreen = !!c.uygun;
                  const ihlalList = c.ihlaller || [];
                  const uyariList = c.uyarilar || [];
                  return (
                    <button
                      type="button"
                      key={c.personel_id}
                      disabled={busy}
                      onClick={() => applyEdit(c.personel_id)}
                      data-testid={`assign-${c.personel_id}`}
                      data-uygun={String(isGreen)}
                      data-durum-renk={isGreen ? "green" : "red"}
                      className={`w-full text-left px-3 py-2.5 rounded-md border transition-colors ${
                        c.mevcut
                          ? "border-primary bg-primary/5"
                          : isGreen
                            ? "border-emerald-200 bg-emerald-50/40 hover:bg-emerald-50"
                            : "border-red-200 bg-red-50/40 hover:bg-red-50"
                      }`}
                    >
                      <div className="flex items-start gap-2.5">
                        {isGreen
                          ? <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0 mt-0.5" />
                          : <XCircle className="w-4 h-4 text-red-600 shrink-0 mt-0.5" />}
                        <div className="flex-1 min-w-0 space-y-0.5">
                          <div className="flex items-center flex-wrap gap-1.5">
                            <span
                              className={`text-sm font-bold ${isGreen ? "text-emerald-700" : "text-red-700"}`}
                              data-testid={`candidate-name-${c.personel_id}`}
                            >
                              {c.ad_soyad}
                            </span>
                            {c.onerilen && (
                              <Badge className="bg-emerald-600 text-white text-[10px] px-1.5 py-0 h-4">
                                <Star className="w-2.5 h-2.5 mr-0.5" />Önerilen
                              </Badge>
                            )}
                            {c.mevcut && (
                              <Badge variant="outline" className="text-[10px] px-1.5 py-0 h-4">Mevcut</Badge>
                            )}
                          </div>
                          <div className="text-xs text-foreground/80" data-testid={`candidate-required-${c.personel_id}`}>
                            Çalışması gereken: <span className="font-mono font-semibold">{c.hedef_saat} saat</span>
                          </div>
                          <div className="text-xs text-foreground/80" data-testid={`candidate-current-${c.personel_id}`}>
                            Mevcut çalışma: <span className="font-mono font-semibold">{c.mevcut_saat} saat</span>
                          </div>
                          {!isGreen && ihlalList.length > 0 && (
                            <div className="text-xs text-red-700 font-medium pt-0.5" data-testid={`candidate-reason-${c.personel_id}`}>
                              İhlal: {ihlalList.join(", ")}
                            </div>
                          )}
                          {uyariList.length > 0 && (
                            <div className="text-xs text-amber-700" data-testid={`candidate-warning-${c.personel_id}`}>
                              Uyarı: {uyariList.join(", ")}
                            </div>
                          )}
                        </div>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => setEditing(null)}>Kapat</Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </div>
    </TooltipProvider>
  );
}

function ViolationBadge({ violation, tarih, slot, onSwap }) {
  if (!violation) return null;
  const hard = violation.tur === "hard";
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onSwap();
          }}
          className={`inline-flex items-center justify-center w-4 h-4 rounded-full cursor-pointer hover:scale-110 transition-transform shrink-0 ${
            hard ? "bg-red-600 text-white" : "bg-amber-500 text-white"
          }`}
          data-testid={`violation-badge-${tarih}-${slot}`}
        >
          {hard ? <AlertTriangle className="w-2.5 h-2.5" /> : <Info className="w-2.5 h-2.5" />}
        </button>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs" data-testid={`violation-tooltip-${tarih}-${slot}`}>
        <div className="text-xs font-semibold">{hard ? "Kural İhlali" : "Tercih / Mesai Uyarısı"}</div>
        <div className="text-xs">{violation.mesaj}</div>
      </TooltipContent>
    </Tooltip>
  );
}

function SlotCell({ tarih, slot, personId, personName, personColor, selectedPersonId, onEdit, onSwap, violation }) {
  const isSelectedPerson = !!selectedPersonId && personId === selectedPersonId;
  const hasPerson = !!personId && !!personName;
  const bg = isSelectedPerson ? "#DC2626" : (hasPerson && personColor ? personColor : undefined);
  const fg = isSelectedPerson ? "#FFFFFF" : (hasPerson && personColor ? getContrastTextColor(personColor) : undefined);

  const cellStyle = bg ? { backgroundColor: bg, color: fg } : undefined;
  const ringClass = violation
    ? (violation.tur === "hard" ? "ring-2 ring-inset ring-red-500" : "ring-2 ring-inset ring-amber-400")
    : "";

  return (
    <TableCell
      className={`p-1.5 align-middle transition-colors ${ringClass}`}
      style={cellStyle}
      data-testid={`cell-${tarih}-${slot.key}`}
      data-selected-person={isSelectedPerson ? "true" : "false"}
      data-person-color={hasPerson ? (personColor || "") : ""}
    >
      <div className="flex items-center justify-between gap-1">
        <button
          type="button"
          onClick={onEdit}
          className="group flex-1 text-left inline-flex items-center gap-1.5 text-sm font-semibold px-1.5 py-1 rounded hover:opacity-90 min-h-[28px]"
          style={fg ? { color: fg } : undefined}
          data-testid={`edit-cell-${tarih}-${slot.key}`}
        >
          {hasPerson ? (
            <span className="truncate">{personName}</span>
          ) : (
            <span className="text-muted-foreground/60 text-xs font-normal italic">—</span>
          )}
          <Pencil className="w-3 h-3 opacity-0 group-hover:opacity-100 shrink-0" />
        </button>
        <ViolationBadge violation={violation} tarih={tarih} slot={slot.key} onSwap={onSwap} />
      </div>
    </TableCell>
  );
}
