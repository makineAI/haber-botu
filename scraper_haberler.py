import os
import re
import sys
import time
import requests
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlparse, quote, unquote
from datetime import datetime
from bs4 import BeautifulSoup
from dotenv import load_dotenv

load_dotenv()

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)

# ==========================================
# AYARLAR & ÇALIŞMA PARAMETRELERİ
# ==========================================
BASEROW_TOKEN = (os.environ.get("BASEROW_TOKEN") or "").strip()
BASEROW_TABLE_ID = "1197624"
MIN_YIL = 2026  # 2026 ve sonrası (2027 dahil) alınır, 2025 ve öncesi otomatik durur

HEDEF_SITE = (os.environ.get("HEDEF_SITE") or "forum_makina").strip().lower()
BASLANGIC_SAYFA = max(1, int(os.environ.get("BASLANGIC_SAYFA") or "1"))
BITIS_SAYFA = max(BASLANGIC_SAYFA, int(os.environ.get("BITIS_SAYFA") or "1"))
TARAMA_MODU = (os.environ.get("TARAMA_MODU") or "test").strip().lower()
TEST_MODU = (TARAMA_MODU == "test")

if not BASEROW_TOKEN:
    print("❌ HATA: BASEROW_TOKEN bulunamadı!", flush=True)
    sys.exit(1)

BASEROW_ROWS_API = "https://api.baserow.io/api/database/rows/table"
BASEROW_FIELDS_API = "https://api.baserow.io/api/database/fields/table"
BASEROW_UPLOAD_API = "https://api.baserow.io/api/user-files/upload-file/"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}

AYLAR = {
    "ocak": "01", "şubat": "02", "mart": "03", "nisan": "04",
    "mayıs": "05", "haziran": "06", "temmuz": "07", "ağustos": "08",
    "eylül": "09", "ekim": "10", "kasım": "11", "aralık": "12",
}

STOPWORDS = {
    "ve", "ile", "için", "bir", "da", "de", "bu", "şu", "o", "en", "daha",
    "gibi", "olarak", "kadar", "sonra", "önce", "yeni", "türkiye", "sektörü",
    "haber", "haberi", "açıkladı", "belirtti", "söyledi", "oldu", "etti",
}

# ==========================================
# URL, METİN & TARİH YARDIMCILARI
# ==========================================
def safe_url(raw_url, base_url=""):
    if not raw_url:
        return ""
    u = str(raw_url).strip()
    if base_url and not u.startswith("http"):
        u = urljoin(base_url, u)
    if u.startswith("http://www.forummakina.com.tr"):
        u = u.replace("http://", "https://", 1)
    parsed = urlparse(u)
    safe_path = quote(unquote(parsed.path), safe="/%")
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{parsed.scheme}://{parsed.netloc}{safe_path}{query}"

def normalize_url_key(raw_url):
    u = safe_url(raw_url)
    if not u:
        return ""
    parsed = urlparse(u)
    netloc = parsed.netloc.lower().replace("www.", "")
    path = parsed.path.rstrip("/").lower()
    return f"{netloc}{path}"

def normalize_title(text):
    if not text:
        return ""
    tr_map = str.maketrans("ÇĞİÖŞÜçğıöşü", "cgiosucgiosu")
    t = str(text).translate(tr_map).lower()
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()

def tokenize(text):
    return {w for w in normalize_title(text).split() if len(w) > 2 and w not in STOPWORDS}

def extract_year(text):
    m = re.search(r"\b(20\d{2})\b", str(text or ""))
    return int(m.group(1)) if m else None

def parse_turkish_date(text, expected_year=None):
    if not text:
        return None
    s = re.sub(r"\s+", " ", str(text)).strip()

    iso_m = re.search(r"\b(20\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b", s)
    if iso_m:
        y = int(iso_m.group(1))
        if expected_year is None or y == expected_year:
            return f"{iso_m.group(1)}-{iso_m.group(2)}-{iso_m.group(3)}"

    num_m = re.search(r"\b(0?[1-9]|[12]\d|3[01])[./-](0?[1-9]|1[012])[./-](20\d{2})\b", s)
    if num_m:
        y = int(num_m.group(3))
        if expected_year is None or y == expected_year:
            return f"{num_m.group(3)}-{num_m.group(2).zfill(2)}-{num_m.group(1).zfill(2)}"

    low = s.lower()
    for ay_adi, ay_no in AYLAR.items():
        pattern = rf"\b(0?[1-9]|[12]\d|3[01])\s+{ay_adi}\s+(20\d{{2}})\b"
        m = re.search(pattern, low)
        if m:
            y = int(m.group(2))
            if expected_year is None or y == expected_year:
                return f"{y}-{ay_no}-{m.group(1).zfill(2)}"

    return None

# ==========================================
# REKLAM, KOPYA & KATEGORİ MOTORU
# ==========================================
def reklam_veya_cop_mu(baslik, tam_metin="", link=""):
    b_low = (baslik or "").lower()
    l_low = (link or "").lower()

    if any(x in l_low for x in ["/video/", "utm_source=", "reklam", "sponsor"]):
        return True, "Video/Reklam URL"

    yasakli = [
        "canlı yayın", "sayısı çıktı", "sayımız çıktı", "bayram tebriği",
        "bayramı tebriği", "kutlama mesajı", "vefat", "başsağlığı",
        "sponsorlu", "ilanıdır", "çekiliş", "hediye"
    ]
    for kelime in yasakli:
        if kelime in b_low:
            return True, f"Yasaklı başlık ({kelime})"

    if tam_metin and len(tam_metin.strip()) < 150:
        return True, f"Gövde metni çok kısa ({len(tam_metin.strip())} krk)"

    return False, ""

def benzer_haber_var_mi(baslik, hafiza):
    norm_yeni = normalize_title(baslik)
    tokens_yeni = tokenize(baslik)
    if not norm_yeni:
        return True

    for kayitli_norm, kayitli_tokens in hafiza["titles"]:
        if SequenceMatcher(None, norm_yeni, kayitli_norm).ratio() >= 0.72:
            return True
        if tokens_yeni and kayitli_tokens:
            kesisim = len(tokens_yeni & kayitli_tokens)
            birlesim = len(tokens_yeni | kayitli_tokens)
            if birlesim > 0 and (kesisim / birlesim) >= 0.65:
                return True
            min_len = min(len(tokens_yeni), len(kayitli_tokens))
            if min_len >= 4 and (kesisim / min_len) >= 0.80:
                return True
    return False

def get_baserow_kategori_map():
    """Baserow'daki kategori seçeneklerinin birebir harf duyarlı adlarını okur."""
    kat_map = {}
    try:
        res = requests.get(
            f"{BASEROW_FIELDS_API}/{BASEROW_TABLE_ID}/",
            headers={"Authorization": f"Token {BASEROW_TOKEN}"},
            timeout=15,
        )
        if res.status_code == 200:
            for field in res.json():
                if field.get("name") == "kategori":
                    for opt in field.get("select_options", []):
                        val = opt.get("value", "").strip()
                        if val:
                            kat_map[val.lower()] = val
    except Exception:
        pass
    return kat_map

def kategori_belirle(baslik, tam_metin, kat_map=None):
    b_low = (baslik or "").lower()
    m_low = (tam_metin or "").lower()

    kurallar = {
        "İstif Makineleri": [
            "forklift", "istif", "transpalet", "reach truck", "iç lojistik",
            "intralojistik", "depo", "antrepo", "elleçleme", "linde", "jungheinrich",
            "still", "toyota material", "hasel", "raf sistemi"
        ],
        "İş Makineleri": [
            "ekskavatör", "yükleyici", "loder", "greyder", "dozer", "silindir",
            "platform", "personel yükseltici", "vinç", "kırıcı", "jeneratör",
            "hidromek", "volvo ce", "caterpillar", "borusan cat", "bobcat",
            "genie", "skyjack", "jcb", "komatsu", "hitachi", "develon", "sany",
            "xcmg", "zoomlion", "liugong", "makine kontrol", "filo"
        ],
        "Fuar & Etkinlik": [
            "fuar", "bauma", "komatek", "conexpo", "logitrans", "konferans",
            "zirve", "etkinlik", "sponsor", "data center istanbul", "sempozyum", "kongre"
        ],
        "İnşaat & Şantiye": [
            "şantiye", "inşaat", "beton", "maden", "ocak", "hafriyat",
            "altyapı", "tünel", "köprü", "baraj", "santral", "ges", "res", "yol"
        ],
        "Fabrika & Yatırım": [
            "fabrika", "üretim tesisi", "osb", "organize sanayi", "satın al",
            "bünyesine kat", "iş ortaklığı", "distribütör", "yatırım", "kapasite artış"
        ],
        "Finans & Pazar": [
            "vergi", "anti-damping", "gümrük", "ihracat", "ithalat", "leasing",
            "finansman", "kredi", "enflasyon", "pazar payı", "satış adedi", "ticaret önlemleri"
        ],
    }

    puanlar = {}
    for kat, kelimeler in kurallar.items():
        puan = 0
        for k in kelimeler:
            if k in b_low:
                puan += 5
            if k in m_low:
                puan += 2
        puanlar[kat] = puan

    en_iyi_kat = max(puanlar, key=puanlar.get)
    secilen = en_iyi_kat if puanlar[en_iyi_kat] >= 4 else "Genel Sektörel"

    if kat_map and secilen.lower() in kat_map:
        return kat_map[secilen.lower()]
    return secilen

def akilli_sektorel_ozet_olustur(baslik, tam_metin, portal):
    temiz_metin = re.sub(r"\s+", " ", tam_metin).strip()
    ham_cumleler = re.split(r"(?<=[.!?])\s+", temiz_metin)

    cop_ifadeler = [
        "devamını oku", "tıklayınız", "abone ol", "paylaş", "etiketler",
        "ilgili haberler", "bizi takip edin", "izinsiz olarak kopyalanıp",
    ]
    cumleler = [
        c.strip() for c in ham_cumleler
        if 35 <= len(c.strip()) <= 400 and not any(cop in c.lower() for cop in cop_ifadeler)
    ]

    if not cumleler:
        kisa = temiz_metin[:320].rsplit(" ", 1)[0] + "..."
        return f"• {kisa}\n\n📌 Kaynak: {portal}"

    anahtarlar = {
        "forklift": 4, "ekskavatör": 4, "vinç": 4, "loder": 4, "yükleyici": 4,
        "istif": 4, "platform": 4, "dozer": 4, "greyder": 4, "maden": 4,
        "şantiye": 3, "lojistik": 4, "depo": 4, "filo": 4, "sipariş": 4,
        "teslimat": 4, "ihale": 4, "yatırım": 4, "fabrika": 4, "osb": 4,
        "vergi": 4, "milyon": 4, "milyar": 4, "2026": 3, "2027": 4,
    }

    puanli = []
    for idx, cumle in enumerate(cumleler):
        puan = 6 if idx == 0 else (3 if idx == 1 else 0)
        cl = cumle.lower()
        for k, w in anahtarlar.items():
            if k in cl:
                puan += w
        if re.search(r"\b\d+([.,]\d+)?\s*(%|ton|adet|milyon|milyar|kw|hp|tl|dolar|euro)\b", cl):
            puan += 5
        puanli.append((puan, idx, cumle))

    secilenler = sorted(sorted(puanli, key=lambda x: x[0], reverse=True)[:4], key=lambda x: x[1])
    maddeler = [
        "• " + re.sub(
            r"(\b\d+(?:[.,]\d+)?\s*(?:%|ton|adet|milyon|milyar|kW|HP|TL|Dolar|Euro|USD|EUR)\b)",
            r"**\1**",
            c,
            flags=re.I,
        )
        for _, _, c in secilenler
    ]
    return "\n".join(maddeler) + f"\n\n📌 Kaynak: {portal}"

# ==========================================
# BASEROW HAFIZA, GÖRSEL & KAYIT
# ==========================================
def get_existing_hafiza():
    hafiza = {"url_keys": set(), "titles": [], "kat_map": get_baserow_kategori_map()}
    next_url = f"{BASEROW_ROWS_API}/{BASEROW_TABLE_ID}/?user_field_names=true&size=200"
    headers = {"Authorization": f"Token {BASEROW_TOKEN}"}
    try:
        while next_url:
            res = requests.get(next_url, headers=headers, timeout=20)
            if res.status_code != 200:
                break
            data = res.json()
            for row in data.get("results", []):
                row_url = row.get("url") or row.get("URL") or row.get("link")
                row_title = row.get("haber_basligi") or row.get("Haber Başlığı")
                if row_url:
                    hafiza["url_keys"].add(normalize_url_key(row_url))
                if row_title:
                    hafiza["titles"].append((normalize_title(row_title), tokenize(row_title)))
            next_url = data.get("next")
        print(f"📋 Baserow hafızası yüklendi: {len(hafiza['url_keys'])} kayıt.", flush=True)
    except Exception as e:
        print(f"⚠️ Baserow hafıza okuma uyarısı: {e}", flush=True)
    return hafiza

def download_and_upload_image(img_url, referer_url=""):
    if not img_url:
        return None, None

    target_url = safe_url(img_url)
    last_mod_date = None

    try:
        dl_headers = {**HEADERS}
        if referer_url:
            dl_headers["Referer"] = referer_url

        r = requests.get(target_url, headers=dl_headers, timeout=20)
        if r.status_code != 200 or len(r.content) < 1500:
            if target_url.startswith("https://"):
                r = requests.get(target_url.replace("https://", "http://", 1), headers=dl_headers, timeout=20)
        if r.status_code != 200 or len(r.content) < 1500:
            print(f"   ⚠️ Görsel indirilemedi (Kod {r.status_code}): {target_url}", flush=True)
            return None, None

        lm_header = r.headers.get("Last-Modified")
        if lm_header:
            try:
                last_mod_date = parsedate_to_datetime(lm_header).strftime("%Y-%m-%d")
            except Exception:
                pass

        ctype = r.headers.get("Content-Type", "image/jpeg").split(";")[0].strip().lower()
        if not ctype.startswith("image/"):
            return None, last_mod_date

        ext = "png" if "png" in ctype else ("webp" if "webp" in ctype else "jpg")
        fname = f"haber_{int(time.time() * 1000)}.{ext}"

        up = requests.post(
            BASEROW_UPLOAD_API,
            headers={"Authorization": f"Token {BASEROW_TOKEN}"},
            files={"file": (fname, r.content, ctype)},
            timeout=25,
        )
        if up.status_code in [200, 201]:
            return up.json().get("name"), last_mod_date
        else:
            print(f"   ⚠️ Baserow görsel yükleme hatası: {up.status_code}", flush=True)
    except Exception as e:
        print(f"   ⚠️ Görsel işlem hatası: {e}", flush=True)

    return None, last_mod_date

def save_news_to_baserow(fields, hafiza):
    url_key = normalize_url_key(fields["url"])
    baslik = fields["haber_basligi"]

    res = requests.post(
        f"{BASEROW_ROWS_API}/{BASEROW_TABLE_ID}/?user_field_names=true",
        headers={"Authorization": f"Token {BASEROW_TOKEN}", "Content-Type": "application/json"},
        json=fields,
        timeout=20,
    )
    if res.status_code in [200, 201]:
        hafiza["url_keys"].add(url_key)
        hafiza["titles"].append((normalize_title(baslik), tokenize(baslik)))
        print(
            f"   ✅ Eklendi [{fields['portal']}] [{fields['kategori']}] "
            f"[Tarih: {fields['yayin_tarihi']}] [Metin: {len(fields['Haber'])} krk]: {baslik[:55]}...",
            flush=True,
        )
        time.sleep(0.4)
        return True
    else:
        print(f"   ❌ Baserow kayıt hatası ({res.status_code}): {res.text[:220]}", flush=True)
        return False

# ==========================================
# SİTE 1: FORUM MAKİNA
# ==========================================
def parse_forum_makina_detail(article_url, fallback_title, fallback_img, expected_year):
    r = requests.get(article_url, headers=HEADERS, timeout=20)
    if r.status_code != 200:
        print(f"   ⚠️ Detay sayfası açılamadı (Kod {r.status_code}): {article_url}", flush=True)
        return None

    soup = BeautifulSoup(r.content, "html.parser")
    panel = soup.select_one("#pnlNewsDetail")
    if not panel:
        print(f"   ⚠️ #pnlNewsDetail bulunamadı: {article_url}", flush=True)
        return None

    detail_date_el = panel.select_one(".detailDate")
    detail_year = extract_year(detail_date_el.get_text(strip=True)) if detail_date_el else expected_year
    if detail_year is None or detail_year < MIN_YIL:
        return {"skip_old": True, "year": detail_year}

    news_detail = panel.select_one(".newsDetail")
    if not news_detail:
        print(f"   ⚠️ .newsDetail bulunamadı: {article_url}", flush=True)
        return None

    title_el = news_detail.select_one("table.likeSpace td.title span")
    baslik = re.sub(r"\s+", " ", title_el.get_text(" ", strip=True)).strip() if title_el else fallback_title

    img_url = ""
    for img in news_detail.find_all("img", src=True):
        src = img["src"].strip()
        low_src = src.lower()
        if "userfiles/image" in low_src or "sosyal" in low_src or "banner" in low_src:
            continue
        if "gallery/news" in low_src:
            img_url = safe_url(src, "https://www.forummakina.com.tr")
            break
    if not img_url and fallback_img:
        img_url = safe_url(fallback_img, "https://www.forummakina.com.tr")

    for junk in news_detail.select("table.likeSpace, script, style, iframe, .share, .twit"):
        junk.decompose()

    norm_baslik = normalize_title(baslik)
    paragraflar = []
    seen = set()

    for tag in news_detail.find_all(["p", "h2", "h3", "h4", "li"]):
        txt = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()
        if not txt or len(txt) < 10:
            continue
        if not paragraflar and normalize_title(txt) == norm_baslik:
            continue
        if txt not in seen:
            seen.add(txt)
            paragraflar.append(txt)

    tam_metin = "\n\n".join(paragraflar)
    if len(tam_metin) < 150:
        print(f"   ⚠️ Gövde metni eksik/çok kısa ({len(tam_metin)} krk), atlandı: {baslik[:50]}", flush=True)
        return None

    uploaded_img_name, img_last_mod = download_and_upload_image(img_url, article_url)
    if not uploaded_img_name:
        print(f"   ⚠️ Kapak görseli alınamadı, kayıt atlandı: {baslik[:50]}", flush=True)
        return None

    yayin_tarihi = None
    tarih_kaynagi = ""

    if img_last_mod and extract_year(img_last_mod) == detail_year:
        yayin_tarihi = img_last_mod
        tarih_kaynagi = "Görsel sunucu tarihi"
    else:
        body_date = parse_turkish_date(tam_metin[:1200], expected_year=detail_year)
        if body_date:
            yayin_tarihi = body_date
            tarih_kaynagi = "Haber içi tarih"
        elif detail_year == datetime.now().year:
            yayin_tarihi = datetime.now().strftime("%Y-%m-%d")
            tarih_kaynagi = "Yıl eşleşmesi (gün bilgisi sitede yok)"
        else:
            yayin_tarihi = f"{detail_year}-01-01"
            tarih_kaynagi = "Sadece yıl bilgisi"

    print(f"   📅 Tarih bulundu ({tarih_kaynagi}): {yayin_tarihi}", flush=True)

    return {
        "baslik": baslik,
        "tam_metin": tam_metin,
        "uploaded_img_name": uploaded_img_name,
        "yayin_tarihi": yayin_tarihi,
    }

def scrape_forum_makina(hafiza):
    print(
        f"\n=== [FORUM MAKİNA] Sayfa {BASLANGIC_SAYFA} - {BITIS_SAYFA} | Mod: {TARAMA_MODU.upper()} ===",
        flush=True,
    )
    eklenen = 0
    base_host = "https://www.forummakina.com.tr"

    for page in range(BASLANGIC_SAYFA, BITIS_SAYFA + 1):
        list_url = f"{base_host}/tr/haberler" if page == 1 else f"{base_host}/tr/haberler?Page={page}"
        print(f"\n[*] Sayfa {page} taranıyor: {list_url}", flush=True)

        try:
            r = requests.get(list_url, headers=HEADERS, timeout=20)
            if r.status_code != 200:
                print(f"[-] Liste sayfası erişim kodu: {r.status_code}", flush=True)
                break

            soup = BeautifulSoup(r.content, "html.parser")
            list_panel = soup.select_one("#pnlNewsList ul.newsSpace")
            if not list_panel:
                print("[-] #pnlNewsList ul.newsSpace alanı bulunamadı.", flush=True)
                break

            items = list_panel.select("li.news")
            print(f"[+] Sayfa {page}: {len(items)} haber kartı bulundu.", flush=True)
            if not items:
                break

            eski_sayac = 0
            for item in items:
                title_div = item.select_one(".newsShort .title")
                link_a = item.select_one(".newsShort a[href]") or item.find("a", href=True)
                if not title_div or not link_a:
                    continue

                baslik = re.sub(r"\s+", " ", title_div.get_text(" ", strip=True)).strip()
                article_url = safe_url(link_a["href"], base_host)
                url_key = normalize_url_key(article_url)

                date_div = item.select_one(".newsShort .date")
                list_year = extract_year(date_div.get_text(strip=True)) if date_div else None

                if list_year is not None and list_year < MIN_YIL:
                    eski_sayac += 1
                    if eski_sayac >= 3:
                        print(f"[⏹] {list_year} yılına ulaşıldı; {MIN_YIL}+ taraması sonlandırıldı.", flush=True)
                        return eklenen
                    continue
                eski_sayac = 0

                if url_key in hafiza["url_keys"]:
                    continue
                if benzer_haber_var_mi(baslik, hafiza):
                    print(f"   🔁 Benzer haber atlandı: {baslik[:50]}", flush=True)
                    hafiza["url_keys"].add(url_key)
                    continue

                cop_mu, sebep = reklam_veya_cop_mu(baslik, "", article_url)
                if cop_mu:
                    print(f"   🚫 Filtrelendi ({sebep}): {baslik[:50]}", flush=True)
                    continue

                thumb_el = item.find("img", src=True)
                thumb_url = safe_url(thumb_el["src"], base_host) if thumb_el else ""

                detay = parse_forum_makina_detail(article_url, baslik, thumb_url, list_year)
                if not detay:
                    continue
                if detay.get("skip_old"):
                    eski_sayac += 1
                    if eski_sayac >= 3:
                        print(f"[⏹] {detay.get('year')} yılına ulaşıldı; tarama durduruldu.", flush=True)
                        return eklenen
                    continue

                cop_mu_detay, sebep_detay = reklam_veya_cop_mu(detay["baslik"], detay["tam_metin"], article_url)
                if cop_mu_detay:
                    print(f"   🚫 Detay filtrelendi ({sebep_detay}): {detay['baslik'][:50]}", flush=True)
                    continue

                kategori = kategori_belirle(detay["baslik"], detay["tam_metin"], hafiza.get("kat_map"))
                ozet = akilli_sektorel_ozet_olustur(detay["baslik"], detay["tam_metin"], "Forum Makina")

                kayit = {
                    "haber_basligi": detay["baslik"],
                    "gorsel": [{"name": detay["uploaded_img_name"]}],
                    "Haber": detay["tam_metin"],
                    "haber_ozeti": ozet,
                    "yayin_tarihi": detay["yayin_tarihi"],
                    "portal": "Forum Makina",
                    "kategori": kategori,
                    "url": article_url,
                }

                if save_news_to_baserow(kayit, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        print("[📍] TEST MODU: 1 örnek haber başarıyla doğrulandı ve eklendi.", flush=True)
                        return eklenen

        except Exception as e:
            print(f"   ⚠️ Sayfa {page} hatası: {e}", flush=True)
            break

    return eklenen

# ==========================================
# MODÜLER SİTE KAYIT DEFTERİ (YENİ SİTELER BURAYA EKLENECEK)
# ==========================================
SITES = {
    "forum_makina": scrape_forum_makina,
}

def main():
    print(
        f"🚀 MAKİNEAI HABER BOTU BAŞLIYOR | Hedef: {HEDEF_SITE} | "
        f"Sayfa: {BASLANGIC_SAYFA}-{BITIS_SAYFA} | Mod: {TARAMA_MODU.upper()}",
        flush=True,
    )
    hafiza = get_existing_hafiza()
    toplam_eklenen = 0

    if HEDEF_SITE == "tumu":
        for site_adi, func in SITES.items():
            toplam_eklenen += func(hafiza)
    elif HEDEF_SITE in SITES:
        toplam_eklenen += SITES[HEDEF_SITE](hafiza)
    else:
        print(f"❌ HATA: Bilinmeyen hedef site '{HEDEF_SITE}'. Mevcut siteler: {list(SITES.keys())}", flush=True)
        sys.exit(1)

    print(f"\n🏁 TAMAMLANDI! Baserow'a eklenen yeni haber sayısı: {toplam_eklenen}", flush=True)

if __name__ == "__main__":
    main()
