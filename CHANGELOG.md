# Değişiklik Günlüğü (CHANGELOG)

Bu proje [Semantik Sürümleme (SemVer)](https://semver.org/) standardını takip eder.

## [2.0.0] - 2026-12-10

### Yeni Özellikler
- **Google OR-Tools CP-SAT Nöbet Motoru (`backend/engine/`):** Eski açgözlü (greedy) algoritma ve `preference_rules.py` monkey-patch yapısı kaldırılarak tüm ayı bütünsel optimize eden modüler CP-SAT motoru (`cpsat_solver.py`, `leave_rules.py`, `validator.py`, `explainer.py`, `constants.py`) yazıldı.
- **Sabit 09:00 Vardiya Sistemi:** Tüm 24s sağlık (09:00–09:00), 24s sürücü (09:00–09:00), 12s gündüz sürücü (09:00–21:00) ve 12s gece sürücü (21:00–09:00) vardiyaları 09:00 başlangıcına sabitlendi; 12s↔24s geçişindeki 1 saatlik boşluk ortadan kaldırıldı.
- **Kesin Yıllık İzin Kuralları:** Başlangıç ve bitiş günleri dahil (`bitiş − başlangıç + 1`), izin başlangıcından 4 gün önce zorunlu nöbet, öncesinde 3 boş gün, izin bitiminden sonraki ilk gün zorunlu nöbet; ay/yıl geçişleri ve mükerrer düşümsüz hafta içi × 8s mesai hesabı eklendi.
- **Sürücü Yetkili Sağlık Personeli Önceliği:** Sürücü zorunlu hedefleri tamamlandıktan sonra sürücü yetkili Paramedik/ATT personeline 24s öncelikli (gerekirse 12s) otomatik sürücü nöbeti atanması ve sağlıkçının zorunlu mesaisinin sürücü fazla mesaisinden öncelikli tutulması modellendi.
- **Tam Manuel Düzenleme Özgürlüğü:** Manuel atamalar hiçbir nöbet kuralı nedeniyle engellenmez. Seçim ekranında istasyonun tüm personelleri yeşil (uygun) / kırmızı (tüm ihlal nedenleri ile) ve "Çalışması gereken / Mevcut çalışma" saatleriyle listelenir; "Boş Bırak" seçeneği ve anlık tam ay yeniden doğrulama eklendi.
- **Çözümsüzlük Analizi & Doğrulanmış Alternatifler:** CP-SAT `assumptions` / UNSAT Core + sadeleştirme + matematiksel ön kontrol ile çözümsüzlük nedenleri ve doğrulanmış çözüm alternatifleri eklendi; `optimal`, `feasible`, `infeasible`, `timeout` durumları ayrıldı.
- **7 Sütunlu Liste & Renkli Excel/PDF Çıktıları:** Soldan sağa `Tarih | Gün | Paramedik | ATT | Gündüz Sürücü | Gece Sürücü | 24 Saat Sürücü` düzeni; tüm personel türleri için hazır + özel renk paleti, WCAG kontrastlı metin ve renkli Excel/PDF dışa aktarımı eklendi.
- **Ayarlar Genişletmesi:** Aylık maksimum gün aşırı nöbet limiti (varsayılan 3) ve 24s sonrası maksimum dinlenme süresi istasyon bazında yapılandırılabilir hale getirildi.
- **Yarım Gün Resmi Tatil Desteği (4 Saat Düşüm):** 28 Ekim Cumhuriyet Bayramı Arefesi, Ramazan Bayramı Arefesi, Kurban Bayramı Arefesi ve istasyona özel yarım gün tatiller için aylık zorunlu mesaiden 4 saat düşüm (yıllık izinle çakışmada mükerrer düşüm olmadan) eklendi.
- **Kullanıcı Kontrollü Personel Renkleri:** Personellere otomatik renk atanması tamamen kaldırıldı; renk atanmayan personeller tabloda, Excel'de ve PDF'de renksiz gösterilir.
- **Gerçek Vardiya Bitiş Saatli Dinlenme & CP-SAT Ağırlık Garantisi:** Maksimum dinlenme aralığı gerçek vardiya bitiş/başlangıç saatleri (`s_cur - e_prev <= M*24`) üzerinden denetlenir; CP-SAT amaç fonksiyonu ağırlıkları matematiksel katman baskınlığını garanti edecek biçimde kalibre edildi.
- **Uygulama Sürüm Takibi:** Kök `VERSION` dosyası, `/api/version` ve `/api/health` sürüm uç noktaları, derleme sırasında üretilen `generatedVersion.js`, frontend-backend sürüm uyum kontrolü ve tüm ana ekranlarda sol alt köşede sürekli görünür `v2.0.0 | Derleme: ... | Commit: ...` bileşeni eklendi.

### Kaldırılanlar
- Kişisel 12/24 saat sürücü nöbet tercihi (`surucu_tercihi`) arayüzden ve nöbet motorundan kaldırıldı (eski veritabanı kayıtları hatasız yoksayılır).
- `preference_rules.py` içe aktarma zamanı monkey-patching mekanizması kaldırıldı.
- Yıllık izinleri rastgele yoksayabilen "Rastgele Göz Ardı Et" davranışı kaldırıldı.

### Düzeltilen Kritik Hatalar & Güvenlik
- `preference_rules.pick_best` erken havuz daraltması nedeniyle uygun personel varken boş Paramedik/ATT günleri oluşması giderildi.
- Manuel ATT düzenlemesinde `assignments` dizisinden Paramedik kaydının silinmesi hatası, tek doğruluk kaynağı (`gunler → assignments`) mimarisiyle kökten giderildi.
- `Schedule.jsx` içinde üretim sonrası uyarıların anında silinmesi düzeltildi.
- `Dashboard.jsx` ve `CarryoverCard.jsx` yeni Paramedik/ATT rollerine uyumlu hale getirildi.
- `holidays_router.py` özel tatil ekleme/silme işlemlerine istasyon izolasyonu ve yetkilendirme eklendi; resmi tatil takvimi 2035'e kadar genişletildi ve frontend yıl listeleri dinamik yapıldı.
- `backend/.env` Git takibinden çıkarıldı, `.env.example` eklendi; ilk giriş şifre değişim zorunluluğu backend API'de zorunlu kılındı; `token_version` ile şifre değişiminde eski JWT iptali, login rate-limiting, güvenli CORS ve tüm koleksiyonlar için MongoDB indeksleri eklendi.
