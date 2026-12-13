# Here are your Instructions

### Nöbet listesi önizlemesi

- **Oluştur**, düzenlenebilir önizlemeyi açar; istasyonun kayıtlı ayını değiştirmez. Otomatik çözüm çıkmazsa boş bir önizleme açılır, kurallar kendiliğinden gevşetilmez.
- Hücreleri düzenleyin veya boş bırakın. Kural ve mesai uyarıları gösterilir; **Kaydet** düğmesini engellemez. **Vazgeç**, önizlemeyi atıp kayıtlı listeyi tekrar açar.
- Kaydetme sırasında mevcut liste varsa açık onay istenir. Önizleme açıldıktan sonra başka bir kayıt veya düzenleme yapıldıysa sunucu eski önizlemeyi yazmaz.
- Web ve API aynı değişiklikten yayınlanmalıdır. Yeni web eski API’ye otomatik kayıt isteği göndermez; yeni API de eski web’in otomatik kayıt isteğini reddeder.
