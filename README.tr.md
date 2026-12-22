# PCB Heatmap 0.4.1

![PCB Heatmap logosu](docs/icon-preview.png)

![KiCad 10 içinde kararlı durum sıcaklık haritası](docs/screenshots/ui-temperature.png)

Çok katmanlı DC akım dağılımı, gerilim düşümü, bakır kaybı ve tahmini kararlı
**kart sıcaklığı** için ücretsiz, yerel çalışan KiCad 10 eklentisi. Kaynak,
yük ve komponent ısısını kayıtlı PCB görünümüne tıklayarak tanımla; renkli
haritaları katman ve ağ bazında incele. İngilizce ve Türkçe arayüz bulunur.

**0.4.1, 0.4.0 arayüz yenilemesinin ve Linux desteğinin devamıdır.** Ekran
önbellekli kaydırma ve yakınlaştırma ekler, yeniden adlandırılmış stackup
katmanlarını ve via temaslarını düzeltir, yükseltmeden sonra işaretçileri görünür
tutar. Pencere, etkin KiCad PCB renk temasını ve masaüstü vurgu rengini izler;
koyu ya da açık KiCad’in içine oturur. Windows ve Linux için KiCad 10.0 SWIG
ActionPlugin’idir.

Bu bir karşılaştırma ve sıcak nokta araştırma prototipidir; **onaylı amper
kapasitesi hesabı veya doğrulanmış çalışma akımı sınırı değildir**. Kart
sıcaklığını tahmin eder, yarıiletken jonksiyon sıcaklığını vermez. PWM/anahtarlama
kayıplarını kendiliğinden hesaplamaz; hava akışı CFD'si, radyasyon, soğutucu ve
termal arayüz malzemelerini modellemez. Bilinen komponent kayıplarını gir;
kabulleri, daha ince ızgara sonuçlarını ve bağımsız ölçümleri kontrol et.

Analiz bilgisayarda yerel çalışır; hesap, abonelik, haricî çözücü veya başka
bir KiCad analiz eklentisi gerekmez. Kart verileri gönderilmez. NumPy ve
wxPython, KiCad Python'unda önceden bulunmalıdır; eklenti paket kurmaz.

## Kaynak ve test ortamı

Bu çatal **`deepseek-v4.1-flash:1017`** tarafından DeepSeek Harness içinde
**vibecoded** edildi. Sayısal model ve özgün 0.3.4 sürümü Mehmet Emin Yaman'ın
çalışmasıdır; Linux portu, arayüz yeniden yazımı, etkileşim değişiklikleri ve
başarım çalışması yapay zekâ destekli bir oturumda üretildi ve elle yazılmış
mühendislik olarak sunulmaz.

Tüm kontroller **Fedora Linux 44** (KDE Plasma, Wayland) üzerinde **KiCad
10.0.8**, Python 3.14.10, wxPython 4.2.4 (GTK3) ve NumPy 2.4.6 ile, AMD Ryzen 9
5950X (32 mantıksal çekirdek) üzerinde çalıştırıldı. Yerel test grubu dağıtımın
`pcbnew` modülüyle, eklenti ise Flatpak KiCad içinde kurulup denendi. Sonuç: 146
hesap, 72 arayüz, 34 yerel ve 8 paket testi geçti; canvas smoke ve belirlenimci
PCM derlemesi de başarılı.

[English](README.md) · [Sürümler](https://github.com/MEY-26/pcb-heatmap/releases) · [Hata bildir](https://github.com/MEY-26/pcb-heatmap/issues)

## Kurulum

[En son PCB Heatmap sürüm ZIP paketini](https://github.com/MEY-26/pcb-heatmap/releases/latest)
indir ve **Plugin and Content Manager → Dosyadan Kur** bölümünde seç.
Resmî KiCad kataloğunda şu anda Windows için 0.3.4 bulunuyor; yayın durumunu
[PUBLISHING.md](PUBLISHING.md) üzerinden takip et.

Diğer seçenek, bu depodaki `pcb_heatmap` klasörünü aşağıdaki konumlardan birine
kopyalamaktır. Mevcut kurulumu önce eklentilerin tarandığı klasörün dışında
yedekle. Aynı anda iki kurulum yöntemini kullanma; çift araç çubuğu düğmesi
oluşabilir.

| Platform | Eklenti klasörü |
| --- | --- |
| Windows | `%APPDATA%\kicad\10.0\scripting\plugins\pcb_heatmap` |
| Linux, dağıtım KiCad | `~/.local/share/kicad/10.0/scripting/plugins/pcb_heatmap` |
| Linux, Flatpak KiCad | `~/.var/app/org.kicad.KiCad/data/kicad/10.0/scripting/plugins/pcb_heatmap` |

Linux’ta pencere, `pcbnew` ve `numpy` içe aktarabilen bir KiCad Python’una
ihtiyaç duyar; **Kart** bölümü bulduğu yorumlayıcıyı gösterir. Fedora, Debian ve
Arch paketleri bunu sağlar; sandbox’lı bir yapı yalnızca kendi Python’u iki
modülü de içeriyorsa çalışır.

Action Plugins listesini yenile veya PCB editörünü yeniden aç; **Tools →
External Plugins → PCB Heatmap** yolundan başlat. Güncellemeden sonra eklenti
penceresini kapatıp yeniden aç. 24 ve 48 piksellik araç çubuğu simgelerinin
yanında ayrı 64 piksellik katalog ikonu bulunur. Bu sürüm KiCad 10'un yerel
Python ActionPlugin arayüzünü kullanır; IPC eklentisi değildir. Windows’ta
NumPy ve wxPython KiCad 10 Python’uyla birlikte gelir; Linux’ta dağıtımın KiCad
Python’u kullanılır. Paket metadatası iki platformu da bildirir. macOS
sınanmadı.

## 0.4.1 penceresi

Pencere, kontrollerin değil işin etrafında düzenlenmiştir:

- Dar bir araç şeridinde **Kart, Girişler, Model, Sonuçlar, Rapor** bölümleri.
  Kart her bölümde görünür kalır.
- **Görünüm** varsayılan olarak masaüstünü izler; koyu veya açık olarak
  sabitlenebilir. Renkler etkin KiCad PCB temasından (`PCB Editor → Preferences
  → Colors`) ve masaüstü vurgu renginden okunur; hiçbir KiCad penceresi
  değiştirilmez.
- **Uçlar açıktır.** Padleri Ctrl+tık, Shift+sürükle veya komponent tıklamasıyla
  seç, sonra *Kaynak / Yük / Isı olarak ata* düğmesine bas. Girilen değer grubun
  toplamıdır; iletişim kutusu pad başına bölüşümü gösterir (*Pad başına eşit*
  varsayılan, ya da *Bakır alanına göre*). `Bölüşüm…` kuralı sonradan değiştirir.
- **Sonuçlar neyin analiz edildiğini söyler:** ağ başına çekilen akım ve bakır
  kaybı, bakır alanı, via sayısı ve en yüksek via akım yoğunluğu, ağ hücreleri,
  iterasyonlar, geometri/çözücü süresi ve kullanılan işlemci iş parçacıkları.
  Vialar elektriksel modelin parçasıdır: delik çapı ve kaplama kalınlığından
  gövde, geçtiği her bakır katmanını bağlar.
- **Renk ölçekleri** seçilebilir (gökkuşağı varsayılan; viridis, inferno, magma,
  turbo ve gri de var) ve çözüm yeniden çalıştırılmadan değiştirilebilir.
- **Hız ve duyarlılık hazır ayarları** (Hızlı 0,5 mm / Dengeli 0,35 mm / İnce
  0,25 mm) ağı ve çözücü toleransını birlikte ayarlar. Kullanıcı durum
  klasöründeki ağ önbelleği, aynı kart ve ayarlarla tekrar çalıştırmada geometri
  aşamasını atlar.
- **Tekrarlanan çalışmalar ısınmış kalır.** Pencereyle birlikte yaşayan işçi
  süreç, ağı, ısıl çok düzeyli ön koşullayıcıyı ve önceki sıcaklık/gerilimi
  başlangıç tahmini olarak tutar. Altı katmanlı kartta tek ağ için bir uç
  değerini değiştirip yeniden çalıştırmak **17,2 s'den 2,6 s'ye** indi; oturumun
  ilk çalışması tam maliyeti ödemeye devam eder.
- **Harita açıkken kaydırma ve yakınlaştırma akıcıdır.** Her kare aynı çizim
  yolunu kullanır; fare bırakıldığında görünüm değişmez. Taban, ekrandan en az
  ~5× daha ayrıntılıyken (sığdırma yakınlığında) tüm kartı kapsayan bitmap'i
  (en fazla 6144 px), yakınlaştırınca ise önbelleğe alınmış vektör tabanını
  kullanır; her ikisi de ekran çözünürlüğünde bir önbelleğe çizilip pencereye
  1:1 kopyalanır. Statik üst katman (dış çizgi, delikler, via matkapları, pad
  dış çizgileri ve numaraları, referanslar) da aynı şekilde önbelleğe alınır—
  piksel bütçesine sığdıkça tüm kart (Twin-GaN'de sığdırma–4×), daha yakında
  görünüm ve taşma payı—; harita, rol tonları, seçim ve işaretler canlı kalır;
  böylece fare bırakıldığında kare değişmez ve yeniden çizim olmaz. Yüksek
  yakınlaştırmada taşma payı aşılınca önbellek kaydırılır ve yalnızca yeni
  açılan şeritler yeniden çizilir. Twin-GaN'de (1.068 pad, 1.342 via, 2.380
  bakır öğe, 2000×1200 pencere) kare maliyeti sığdırma/2×/4×/8×/16×
  seviyelerinde 84 ms'den 5,4–6,1 ms'ye düştü ve ölçümdeki 60 Hz çizim sınırına
  her yakınlaştırmada ulaştı (medyan 59,7–60,1 fps; sığdırma 11,9'dan 60,1'e,
  2× 26,5'ten 59,7'ye, 4× 50,9'dan 60,1'e); bırakma öncesi ve sonrası kare
  piksel piksel aynıdır. Önbellek sınırlarını aşan uzun kaydırmalar medyanda
  60 fps kaldı (p90 17,6–18,2 ms); 8×'te birkaç üst önbellek kurulum karesi
  ~27–32 ms sürdü. Tekerlek yakınlaştırma her adımda ekran önbelleklerini
  yeniden kurar (2×/4×'te ilk kare ~70/130 ms). Tüm kart bitmap'i Twin-GaN'de
  ~0,4 s (~1 s yoğun on katmanlı kartta), yol önbelleği ~0,07 s sürer.
  2000×1200'de taban önbelleği ~17 MB, üst önbellek yakınlaştırmaya göre
  6–91 MB (4×'te tüm kart üst önbelleği ~91 MB) ve kaydırma yedeği yüksek
  yakınlaştırmada ~17 MB ekler. ~67 MB (1,5× daha az ayrıntı) için
  `board_view.WORLD_BITMAP_LIMIT` değerini 4096'ya düşürün.
- **Bakır folyo kalınlığı** katman başına µm olarak düzenlenebilir; yığın
  değerlerinde bırakmak hiçbir şeyi değiştirmez ve özel değer senaryoyla kaydedilir.
- **İşaretler gizlenebilir** (araç çubuğu pini, `M` veya Katmanlar ve nesneler),
  böylece harita kapanmaz; ayar hatırlanır.
- **Atama doğrudan yapılır**: pade sağ tıkla *Kaynak / Yük / Isı olarak ata*,
  uyarlanan seçim kartını kullan, değer hücresine çift tıkla, satırları Delete
  ile kaldır, Ctrl+Z / Ctrl+Shift+Z ile geri al/yinele.

![Sonuçlar: ağlar, bakır alanı, vialar, hücreler ve süreler](docs/screenshots/ui-dark-results.png)


## Haritalar

| Sıcaklık · °C (işaretler gizli) | Akım yoğunluğu · A/mm² (yakınlaştırılmış) |
| --- | --- |
| ![Kararlı durum sıcaklık haritası](docs/screenshots/board-temperature.png) | ![54 V kaynağı ve 90 A yük çevresinde akım yoğunluğu](docs/screenshots/current-density.png) |

İki görünüm de aynı altı katmanlı analizden. Sıcaklık haritasında haritanın
tamamı okunabilsin diye kaynak/yük işaretleri gizlenmiş; yakınlaştırılmış akım
yoğunluğu görünümünde ise 54 V kaynağı ile 90 A / 30 A yükler görünür durumda,
böylece besledikleri bakırla ilişkilendirilebiliyor. Analiz 761 padli kartta
0,25 mm hücrelerle yapıldı.

## Doğrudan kart görünümü üzerinden kullanım

Ana görünümde kayıtlı PCB'nin padleri, yolları, viaları, dolu zone alanları
ve komponent referansları gösterilir. Katman seçerek o katmanın bakırını
inceleyebilirsin. Dolu zone alanları otomatik okunur; analiz noktası koymak
için zone üzerindeki bakıra da tıklayabilirsin. Kart bilgisinde zone sayıları yer
alır. Boş veya güncel olmayan dolgular için KiCad'de **B** tuşuna basıp
kaydetmek ve eklentide kartı yeniden okumak gerekir.

Pad adı yazmak yerine görünümdeki atama modlarını kullan:

- **Kaynak V:** modu seç, kart üzerindeki bir pade veya bakır noktasına
  tıkla; kaynak gerilimini gir.
- **Yük A:** modu seç, aynı ağdaki başka bir pade veya bakır noktasına
  tıkla; o noktadan çekilecek toplam akımı gir.
- **Isı W:** gerekiyorsa bir konuma tıklayıp komponentin gerçek kaybını gir.
  Isı noktası FR4 üzerinde de olabilir; elektriksel uç oluşturmaz.
- **Seç:** Ctrl tuşuyla birden fazla pade tıkla, ardından bir atama modu seç.
  Girdiğin tek değer seçili pad grubunun tamamına uygulanır. Seçim bütün ağa
  otomatik genişletilmez.

Kaynak, yük ve ısı işaretleri doğrudan PCB üzerinde görünür. Mevcut işarete
tıklayarak değerini düzenleyebilirsin. Yandaki listeden de atamalar
düzenlenebilir veya kaldırılabilir; **Tümünü kaldır** seçeneği de vardır.
Senaryoyu kaydedip yüklemek hem pad gruplarını hem koordinatla tanımlanan
noktasal temasları korur.

Bu görünüm analiz düzenleyicisidir: kaynak PCB'yi, gerçek pad geometrisini,
ağ atamalarını veya şemayı değiştirmez.

## İlk kullanım

**Kaynak ve yük için farklı fiziksel padler seçilir.** Kaynak, akımın bakır
ağa girdiği; yük ise aynı ağdan çıktığı yerdir. Aynı padi hem kaynak hem yük
olarak eklemek kart üzerinde bir akım yolu tanımlamaz ve hata verir.

Bir güç dağıtım ağında iki uçlu basit bir örnek:

1. KiCad'de **B** tuşuna bas, kartı kaydet; eklentide **Kayıtlı PCB'yi yenile**
   düğmesini kullan. Katman kalınlıklarını ve uyarıları kontrol et. Dosyada
   açık bakır/dielektrik stackup tanımı bulunmalıdır.
2. **Kaynak V** modunu seç. Eklentinin kart görünümünde giriş padine tıkla;
   gerçek kaynak gerilimini gir. **5 V** yalnız örnektir, varsayılan değildir.
3. **Yük A** modunu seç. Aynı ağda, akımı çeken devrenin yanında bulunan
   **başka bir fiziksel pade** tıkla ve toplam akımı gir. **1 A** yalnız
   örnektir, varsayılan değildir. Başka ağdaki bir çıkış için ayrı kaynak/yük
   çifti gerekir.
4. Bu ilk bakır yol analizinde **komponent ısısını boş bırak** ve analizi
   çalıştır. İki uç arasındaki kayıtlı bakır dolgular, yollar, padler ve via
   bağlantıları otomatik hesaba katılır.

Kaynak/yük çakışması hatasında yanlış yük satırını kaldırıp diğer fiziksel
padle tekrar ekle. Padler gerçekten ayrı olduğu halde ızgara hücreleri
çakışıyorsa daha ince ızgara kullan. Aynı padi kaynak ve yük olarak seçmek,
ızgarayı incelterek düzeltilemez.

Doğrudan bakır üzerine tıklamak, o koordinat ve katmanda **sanal analiz
teması** oluşturur. Bu temas gerçek pad değildir; çözünmüş ızgarada tek hücre
kaplar. Fiziksel bağlantıyı bir pad temsil ediyorsa o padi kullan. Noktasal
temaslarda, özellikle dar bakır veya başka bir uç yakınında, ızgarayı
incelterek sonucu kontrol et. Kaynak ve yük aynı padi veya aynı çözünmüş
temas hücresini paylaşamaz.

## Gezinme ve sonuçlar

Tekerlek, imlecin bulunduğu noktaya göre yakınlaştırır. Orta veya sağ fare
tuşunu basılı tutup sürükleyerek kartı kaydırabilirsin. **Sığdır** bütün
kartı yeniden gösterir. Referans araması, pad atamadan önce komponenti
bulmayı kolaylaştırır.

Analiz sonrasında sıcaklık (°C), akım yoğunluğu (A/mm²) veya gerilim
sapmasının büyüklüğü (mV), PCB ile hizalı renkli katman olarak gösterilir.
Katman ve ağ filtreleri yalnız **görünümü** değiştirir; bütün katmanlar ve
komşu bakırlar termal hesapta kalır. Aynı sonuç ve gösterim türünde renk
ölçeği katmanlar arasında ortaktır.

Ortam sıcaklığını, üst/alt taşınım katsayısını, via duvar bakırını, ızgara
aralığını ve düğüm bütçesini fiziksel ayarlardan belirle. Via duvar kalınlığı
katman bakırından bağımsızdır; sabit amper/via kuralı kullanılmaz. Daha ince
ızgarayla tekrarlayıp sonucun ve sıcak noktanın kararlı kaldığını kontrol et.
Çözülemeyen temaslar ve bağlantısız yollar hata verir; sahte bağlantı kurulmaz.

KiCad'deki PCB seçimini alma ve elle pad seçme seçenekleri alternatif olarak
kullanılabilir. Ana akış kart görünümündeki tıklamalardır. Analiz her durumda
KiCad'deki kaydedilmemiş değişiklikleri değil kayıtlı dosyayı kullanır.

## Taban malzemesi ve ısı iletkenliği

Termal taban malzemesi **FR4**, **seramik** veya **özel yalıtkan malzeme**
olarak seçilebilir. Malzeme türü yapıyı tanımlar; seçim sayısal iletkenliği
kendiliğinden doldurmaz veya kullanıcının değerlerini değiştirmez. Üreticinin
**W/(m·K)** cinsinden verdiği ısı iletkenliğini **kart düzlemi (XY)** ve
**katmanlar arası (Z)** için ayrı gir. İki alana aynı sayı ancak izotropik
malzeme yaklaşımı uygunsa yazılır. KiCad'deki dielektrik sabiti ve kayıp
tanjantı elektriksel özelliklerdir; bu ısıl değerleri sağlamaz.

Model, bakır dışındaki taban hacminin tamamında bu iki sabit değeri kullanır.
Farklı derinliklerde farklı dielektrikler, yapıştırıcı katmanları ve malzemenin
sıcaklığa bağlı özellikleri ayrı modellenmez. Fiziksel bakır/dielektrik
kalınlıkları kayıtlı KiCad stackup'ından alınmaya devam eder. Yalnız `fr4_k`
içeren eski senaryolarda bu sayı iki yönde de aynen korunur; geçmişten kalan
bu kayıt anahtarı artık genel taban malzemesinin XY iletkenliğini ifade eder.

**Alüminyum / metal çekirdekli PCB** desteklenmeyen yapı olarak gösterilir.
İnce elektriksel yalıtkan ile ayrı metal tabanın farklı fiziksel katmanlar
olarak modellenmesi gerekir. Bütün tabana alüminyumun k değerini vermek
yanıltıcı bir ısı yolu oluşturacağından bu yapı için termal sonuç üretilmez.
Elektriksel yollar geçerliyse, girilen ortam referans sıcaklığındaki DC
gerilim, akım yoğunluğu ve bakır kayıp haritaları yine incelenebilir; bunlar
sıcaklık geri beslemesini veya komponent ısısını içermez.
Alüminyum nitrür (**AlN**) elektriksel olarak yalıtkan bir seramiktir ve seramik
grubuna girer; alüminyum metal tabanlı PCB ile aynı değildir. Via bulunan
kartlarda mevcut via duvarı yaklaşımı, Z iletkenliğinin girilen bakır
iletkenliğinden yüksek olmamasını da gerektirir.

Üreticilerin yapı açıklamaları: [CeramTec seramik tabanlar](https://www.ceramtec-industrial.com/en/products-applications/substrates/aln-substrates)
ve [TCLAD yalıtılmış metal tabanlar](https://tclad.com/products/insulated-metal-substrate/).
Bu kaynaklar malzeme ailelerini açıklar; otomatik hazır değer listesi değildir.

## Girilen değerlerin anlamı

Bir kaynak/yük grubu tek ağa ait olmalıdır. Farklı ağlar için ayrı uçlar
tanımlanır. Pozitif yük akımı ağdan çekilir, negatif değer ağa akım verir.
GND dönüşü için konnektörde 0 V referans, fiziksel olarak ayrı dönüş
padlerinde negatif akım kullanılabilir.

**Komponent ısısı isteğe bağlıdır.** Yalnız kartı ısıtan bilinen komponent
kaybını ekle; rastgele ısı değeri girmek gerekmez. Yüke aktarılan güç PCB ısısı
değildir. Bakır/via kayıplarını çözücü zaten hesaplar; aynı kayıpları elle
ısı kaynağı olarak tekrar ekleme.

Amper/watt değeri seçili grubun toplamıdır; pad sayısıyla çarpılmaz. Dört
ayrı yük grubuna 1'er A yazmak ortak beslemeden **toplam 4 A**
çeker. Dört yük konumunu tek grupta seçip 1 A yazmak ise **toplam 1 A**
anlamına gelir; her konuma 1 A uygulanmaz. Bu sürümde yükler sabit DC
akımıyla tanımlanır. Direnç/sabit güç yükü,
regülatör, kontakt direnci, anahtarlama dalga şekli ve anahtarlama elemanlarının
otomatik devre modelleri henüz yoktur.

Gerilim, elektriksel referansı ve gösterilen gerilim seviyelerini belirler.
Akımın elle belirlendiği bu modelde yolun ısınması **I²R** kaybından
hesaplanır; kaynak gerilimi × yük akımı, yüke aktarılan güçtür ve PCB'de oluşan ısı
olarak kullanılmaz.

## Hesap ve sınırlar

Aktif netlerin bakır geometrisinden çok katmanlı direnç ağı kurulur. Via ve
iletken delikli padler; delik çapı, ayrı duvar kaplaması ve gerçek katman
aralığıyla bağlanır. Katman akımları eşit kabul edilmez; çözümden bulunur.
Kaynak padleri ideal eşpotansiyel temas, yük akımları seçili pad hücrelerine
dağıtılmış akım olarak modellenir.

Yol/via I²R kayıpları ve elle girilen komponent kayıpları termal modele
aktarılır. Yalıtkan taban malzemesi, aktif olmayan netlerin bakırları ve bütün katmanlar ısı
iletimine katılır. Elektriksel olarak ayrı netlerin ısıl etkileşimi korunur.
Bakırın sıcaklığa bağlı direnciyle hesap tekrarlanır; yakınsamayan sonuç
geçerliymiş gibi gösterilmez.

Bu bir 2.5D ızgara yaklaşımıdır. Bakır kesitleri/kenarları örneklenir; via
temas yayılımı yaklaşık modellenir. Dar boşluklar, küçük padler ve kesikler
yeterli çözünürlük ister. Düğüm bütçesi aşılırsa işlem durur; çözünürlük
haber verilmeden düşürülmez. Dolguları kullanıcı KiCad'de güncelleyip kaydeder.

Oval delikli padlerin delik içi bakır kaplaması hesaptan
çıkarılır ve açık uyarı gösterilir. Yuvarlak iletken delikler, geçişli ve
kör viaların gerçek katman aralıkları modellenir. Arayüzün varsayılan bütçesi 500.000 katman hücresidir; Hesap ayarlarında
2.000.000 hücreye kadar artırılabilir. Çözünürlük otomatik düşürülmez.

Üst/alt yüzeyde sabit taşınım kullanılır. Radyasyon, kart kenarı taşınımı,
kasa/hava akışı CFD'si, termal ped/soğutucu ve paket içi jonksiyon/kılıf
modelleri yoktur. Komponent kayıpları elle verilir. Sonuçlar karşılaştırma ve
sıcak nokta araştırması içindir; doğrulanmış çalışma akımı kapasitesi belirlemez.
Üretim değerleri, daha ince ızgara, elle hesap ve gerçek ölçümle doğrulanır.

Sonuçlar yerel `scenario.json`, `result.json` ve `result.npz` dosyalarına
yazılır. NPZ yalnız sayısal diziler içerir, pickle yüklenmez. Hiçbir dosya
gönderilmez. Eklenti PCB, şema, footprint, bağlantı veya proje ayarlarını
değiştirmez/kaydetmez. İptal yalnız ayrı hesap sürecini sonlandırır.

## Doğrulama

Testler; bilinen yol direnci, paralel katmanlar, via katman aralığı/kaplaması,
akım/güç dengesi, taşınımla ısı dengesi, başka nete ısı yayılması, GND dönüş
akımı, bağlantısız uçlar, iptal ve sıcaklık geri beslemesini kontrol eder.
Geçici KiCad örnekleri katman sırası, kesikler, bakır dolgusu, via halkaları
ve pad temaslarını sınar. Kullanıcının kartı test paketine eklenmez.

Depo kökünden test gruplarını ayrı çalıştır. Taşınabilir/paket grupları
geliştirme bağımlılıklarını, arayüz grubu Windows'ta wxPython'u gerektirir.
Yerel grup KiCad 10'un `pcbnew` içeren Python'uyla çalıştırılmalıdır; bu ortam
yoksa testler başarılı sayılarak atlanmaz:

```sh
python ci/run_tests.py portable
python ci/run_tests.py package
python ci/run_tests.py gui
python ci/run_tests.py native
```

Barındırılan taşınabilir/paket CI işinin geçmesi, yerel KiCad veya Windows
arayüz bütünleşmesinin sınandığı anlamına gelmez; bunlar ayrı gruplardır.

Lisans: MIT. `LICENSE` dosyasına bakılabilir.

Aşağıdaki sürüm başlıkları yerel geliştirme adımlarını anlatır; 0.3.4 ilk açık
yayındır. Bu özelliklerin tamamı mevcut pakete dahildir.

## 0.2.0 değişiklikleri

Kart merkezli analiz görünümü eklendi: kayıtlı bakır geometrisi ve
referanslar, pad/bakır noktasına tıklayarak atama, çoklu pad grubu,
düzenlenebilir kart üstü işaretler, yakınlaştırma/kaydırma/sığdırma/arama ve
PCB ile hizalı ısı haritası. Senaryolar pad gruplarının yanında sanal
noktasal temasları da saklar. Dolu zone alanları otomatik okunur ve sayıları
gösterilir. Kart salt okunur kalır; çok katmanlı DC ve tahmini kart sıcaklığı
hesabının yukarıdaki sınırları geçerlidir.


## 0.3.0 değişiklikleri ve kullanım

- Ctrl ile boşluğa, yola, zone'a, deliğe veya viaya yanlışlıkla tıklamak seçili
  pad grubunu bozmaz ve noktasal temas oluşturmaz.
- **Görünürlük…** düğmesinden referansları, pad numaralarını, baskı/yazı/
  çizimleri, yolları, bakır dolguları ve viaları ayrı açıp kapatabilirsin. Bu
  seçenekler yalnız görünümü değiştirir; hesapta gizlenen bakırlar da yer alır.
  Padler ve analiz işaretleri seçilebilir kalır.
- Gerilim kaynağı eklenince **Komponent seçim ağı** o kaynağın ağına geçer.
  Komponent gövdesine tıklandığında yalnız o footprint'in seçilen kaynak ağındaki
  padleri seçilir. Doğrudan pad tıklaması yine tek padi
  seçer. Ctrl ile birden fazla komponent gövdesini biriktirip Yük düğmesine
  basarak gruba toplam akım atayabilirsin. Yük modundayken normal gövde tıklaması
  eşleşen padler için değer penceresi açar. İç katmanlarda bakır nokta seçimi
  korunur. **Tek pad / bakır seçimi** ile bu özelliği kapatabilir veya çoklu
  besleme senaryosunda kutudan başka bir kaynak ağı seçebilirsin.
- Aç/Yenile işlemi kayıtlı PCB'nin yerel analiz kopyasını alır. Her hesap,
  görünümdeki bu kopyanın kendine ait bir kopyası üzerinde çalışır. Hesap sürerken
  asıl PCB'yi düzenleyip kaydedebilirsin; sonuç hâlâ ekrandaki kart kopyasına
  aittir. Yeni PCB düzenlemelerini analize almak için **Yenile** düğmesini kullan.
  Kopya yolu, SHA-256, oluşturulma zamanı ve asıl dosya bilgisi yerel sonuçlara
  kaydedilir. Değiştirilmiş kopyalar ve görüntüyle eşleşmeyen sonuçlar reddedilir.
- Açılır kutuların kendisi/listesi, sekmeler ve tablo başlıkları açık renk
  çizilir. KiCad'in koyu teması bu alanlardaki yazıları gizleyemez; KiCad'in genel
  teması değiştirilmez.
- Hesap motorunda çok seviyeli önkoşullandırma ve önceki çözümden başlama
  kullanılır. Aynı ince ızgaranın denklemleri çözülür; çözünürlük, via aralıkları
  veya diğer katmanların ısıl katkısı azaltılmaz. Yakınsama ve enerji kontrolleri
  korunur. Sonuç dosyasında geometri/hesap/çıktı süreleri ayrı bulunur.



## 0.3.1 yük toplamı ve durdurulan analizler

Giriş panelinde her ağın yük grupları toplanır; çekilen ve verilen akım ayrı
gösterilir. Her satır kendi grup toplamını ekler, akım diğer satırlara otomatik
bölünmez. Aynı pad grubunu yeniden eklemek mevcut değerini düzenler, yanlışlıkla
yeni bir yük oluşturmaz. Eski senaryoların verileri korunur; yinelenen gruplar
gösterilir ve arayüzden tekrar analiz başlatmadan önce kaldırılmaları istenir.

Örneğin üç ayrı 1 A satırı toplam 3 A ister. Amaç üç temas konumunun birlikte
toplam 1 A çekmesiyse bunlar Ctrl ile birlikte seçilip tek gruba 1 A atanır
veya toplam akım bilinçli olarak ayrı satırlara bölünür. Kararlı DC modeli
akımları otomatik olarak dönüştürmez veya küçültmez.

Model geçerlilik sınırını aşarsa, sonlu sayısal değer üretemezse veya yakınsamazsa
hata nedeni ve gerçek ağ bazlı yük toplamları İngilizce/Türkçe açıklanır. Hesap
turu, hücre ve fiziksel ayarlar yapılandırılmış hata ayrıntılarına eklenir. Model
eşiğinin aşılması gerçek kartın o sıcaklığa çıkacağının tahmini değildir; reddedilen
hesap durumları yakınsamış sıcaklık haritası olarak gösterilmez.


## 0.3.2: sıcaklık çözülemediğinde DC yollarını inceleme

Sıcaklık hesabı durduğunda ilk geçerli elektriksel çözüm artık kaybolmaz.
Görünüm **Bakır kayıp yoğunluğu · W/mm²** ile açılır; **Akım yoğunluğu** ve
**Gerilim sapması** da her katman için seçilebilir. Kalıcı bilgi satırı, bakır
direncinin senaryodaki başlangıç ortam sıcaklığında sabit alındığını belirtir.
Bu inceleme verisinde sıcaklık seçeneği bulunmaz. Bunlar referans sıcaklıktaki
DC sonuçlarıdır; çalışma sıcaklığının tahmini veya yakınsamış elektrotermal
sonucun yerine geçen bir veri değildir.

Asıl termal hata korunur, pencerede DC haritalarının hazır olduğu belirtilir.
Sonuç klasörüne `dc-diagnostic.json` ve `dc-diagnostic.npz` yazılır; geçersiz
sıcaklık dizisi yazılmaz. Akımlar, güçler veya başlangıç sıcaklığı değiştirilmez.
İptal, elektriksel bağlantısızlık veya yalnız ısı kaynağı olan senaryolarda
kısmi elektrik sonucu uydurulmaz. Senaryo veya ayarlar değişirse bu haritalar
da geçersizleşir ve yeniden hesap istenir.

Bakır kayıp yoğunluğu, hücredeki Joule kaybının hücre alanına bölünmesidir.
Analiz edilen ağların toplamını gösterir; katmanlarda aynı renk ölçeği kullanılır.
Komponent ısısı veya sıcaklık değildir. Normal yakınsamış sonuçlarda da bu
görünüm bulunur; o durumda yakınsamış sıcaklıktaki bakır kaybı gösterilir.

Üst/alt taşınım değerleri fiziksel kabuldür. Varsayılan 10/10 W/m²K; ölçülmüş
soğutucuyu, kablo üzerinden ısı uzaklaşmasını veya zorlanmış hava akışını
tanımlamaz. Elektriksel yollar bağlı olsa da yüksek sürekli akım bu kabullerle
geçerli kararlı sıcaklık sonucu vermeyebilir. Eklenti harita göstermek için
soğutmayı otomatik artırmaz veya akımı azaltmaz. Sıcaklık senaryosunda gerçek
soğutma koşullarının verileri kullanılmalıdır.


## 0.3.3: genel girişler ve çoklu atama satırları

- Yeni kaynak gerilimi, yük akımı ve komponent ısısı alanları boş açılır.
  Analizin gerektirdiği değerler kullanıcı tarafından girilir; belirli bir
  karta özel değer verilmez. Mevcut atamayı düzenlerken kayıtlı değeri açılır.
- Giriş listesinde Ctrl ile ayrı satırlar, Shift ile satır aralığı seçilebilir.
  **Seçileni kaldır** seçili bütün satırları kaldırır. **Değeri düzenle**, aynı
  türde seçilmiş atamaların hepsine bir değer uygular. Volt, amper ve watt
  farklı anlamlar taşıdığından karışık türler birlikte düzenlenmez.
- Hesap sürerken sayı alanları açık renk ve okunaklı kalır. Alanlar işlem
  bitene kadar kilitlidir; görünüm düzeltmesi fiziksel değerleri değiştirmez.
- Yardım, örnekler ve paket açıklamaları genel PCB terimleri kullanır.
  Mevcut senaryolarda kullanıcının açıkça girdiği değerler korunur.


## 0.3.4: tutarlı açık tema ve hatırlanan hesap ayarları

Düğmelerin üzerine gelme, basılı, odak ve kilitli durumları; araç seçimleri, checkbox'lar, pad listesi ve değer giriş pencereleri eklentinin kendi açık kontrollerini kullanır. KiCad teması değiştirilmez.

Hesap ayarları düzenlemeden sonra, analiz öncesinde ve kapanışta otomatik saklanır; sonraki açılışta geri gelir. Malzeme, düzlem içi/katmanlar arası iletkenlik, ortam, taşınım, via kaplaması, hücre boyu/bütçesi ve sınır işaretleri buna dahildir. Ayarlar kullanıcıya özeldir; PCB dosyaları ve kaynak/yük atamalarıyla karışmaz. Dosya: `%APPDATA%/kicad/pcb_heatmap/calculation-settings.json`. Senaryo dosyaları kendi ayarlarını korur.

Yalnız komponent ısısı verilen analizlerde, elektriksel çözüm için seçilmemiş ağların mevcut pad alanları da çözülür. Ayrı bakır adalarının birleştirilmesini reddeden kontrol korunur; hata artık katman/ağ adını da gösterir.
