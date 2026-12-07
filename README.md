# willhaben dolap botu

10 dakikada bir willhaben'de Viyana'daki en fazla 50 €'luk dolap ilanlarına bakar
(beyaz ya da siyah; yükseklik 200–236 cm, derinlik en fazla 35 cm, genişlik 100–150 cm, 2 ya da 3 kapaklı; aynalıysa belirtir).
Uygun ilanı telefona ntfy bildirimi olarak gönderir. Satıcıya mesajı sen atarsın.

- **Durdurmak:** GitHub'da bu projede *Actions* → soldan *willhaben dolap botu* → sağ üstte `...` → *Disable workflow*. Tekrar açmak için *Enable workflow*.
- **Aramayı değiştirmek:** `bot.py` içindeki *AYARLAR* bölümü (fiyat, ölçüler, hariç kelimeler).

## Mac hatirlaticisi
Mac her 10 dakikada bir GitHub'a "botu calistir" der (Mac acikken).
Kapatmak icin Terminal'e yaz:

    launchctl bootout gui/$(id -u)/com.dolapbotu.tetik
