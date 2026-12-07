import os
import re
import sys
import time
import random
import xml.etree.ElementTree as ET
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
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
MIN_YIL = 2026                # 2026 ve sonrası (2027 dahil) alınır, 2025 ve öncesi otomatik durur
MAX_GUVENLIK_SAYFA = 150      # Tam taramada güvenlik sınırı

HEDEF_SITE = (os.environ.get("HEDEF_SITE") or "maden_ve_ocak").strip().lower()
TARAMA_MODU = (os.environ.get("TARAMA_MODU") or "test").strip().lower()
TEST_MODU = (TARAMA_MODU == "test")

if not BASEROW_TOKEN:
    print("❌ HATA: BASEROW_TOKEN bulunamadı!", flush=True)
    sys.exit(1)

BASEROW_ROWS_API = "https://api.baserow.io/api/database/rows/table"
BASEROW_UPLOAD_API = "https://api.baserow.io/api/user-files/upload-file/"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept-Encoding": "gzip, deflate",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}

# ==========================================
# BAĞLANTI KOPMASINA DAYANIKLI HTTP İSTEMCİSİ
# ==========================================
def build_session():
    s = requests.Session()
    retry = Retry(
        total=3,
        read=3,
        connect=3,
        backoff_factor=2.0,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "POST"],
    )
    adapter = HTTPAdapter(max_retries=retry)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s

SESSION = build_session()

def safe_get(url, headers=None, timeout=35, retries=4, cooldown=3.0):
    req_headers = headers if headers is not None else HEADERS
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            return SESSION.get(url, headers=req_headers, timeout=timeout)
        except Exception as e:
            last_err = e
            if attempt < retries:
                bekleme = cooldown * attempt
                print(f"   ⏳ Bağlantı gecikmesi ({attempt}/{retries}), {bekleme:.0f} sn bekleniyor...", flush=True)
                time.sleep(bekleme)
    raise last_err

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

    iso_m = re.search(r"(20\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", s)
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
# REKLAM, KOPYA & ÖZET MOTORU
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
    hafiza = {"url_keys": set(), "titles": []}
    next_url = f"{BASEROW_ROWS_API}/{BASEROW_TABLE_ID}/?user_field_names=true&size=200"
    headers = {"Authorization": f"Token {BASEROW_TOKEN}"}
    try:
        while next_url:
            res = safe_get(next_url, headers=headers, timeout=25)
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

def download_and_upload_image(img_url, referer_url="", timeout=35):
    if not img_url:
        return None, None

    target_url = safe_url(img_url)
    last_mod_date = None

    try:
        dl_headers = {**HEADERS, "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"}
        if referer_url:
            dl_headers["Referer"] = referer_url

        r = safe_get(target_url, headers=dl_headers, timeout=timeout, retries=3, cooldown=3.0)
        if r.status_code != 200 or len(r.content) < 1500:
            r = safe_get(target_url, headers=HEADERS, timeout=timeout, retries=2, cooldown=3.0)
        if (r.status_code != 200 or len(r.content) < 1500) and target_url.startswith("https://"):
            r = safe_get(target_url.replace("https://", "http://", 1), headers=HEADERS, timeout=timeout, retries=2, cooldown=3.0)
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

        up = SESSION.post(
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

    res = SESSION.post(
        f"{BASEROW_ROWS_API}/{BASEROW_TABLE_ID}/?user_field_names=true",
        headers={"Authorization": f"Token {BASEROW_TOKEN}", "Content-Type": "application/json"},
        json=fields,
        timeout=25,
    )
    if res.status_code in [200, 201]:
        hafiza["url_keys"].add(url_key)
        hafiza["titles"].append((normalize_title(baslik), tokenize(baslik)))
        print(
            f"   ✅ Eklendi [{fields['portal']}] [Tarih: {fields['yayin_tarihi']}] "
            f"[Metin: {len(fields['Haber'])} krk]: {baslik[:55]}...",
            flush=True,
        )
        time.sleep(0.4)
        return True
    else:
        print(f"   ❌ Baserow kayıt hatası ({res.status_code}): {res.text[:220]}", flush=True)
        return False

def is_valid_web_img(src):
    if not src:
        return False
    low = src.lower().strip()
    if low.startswith(("data:", "blob:")):
        return False
    yasakli = ["logo", "icon", "avatar", "sprite", "placeholder", "1x1"]
    return not any(k in low for k in yasakli)

# ==========================================
# SİTE 1: FORUM MAKİNA (DOĞRULANMIŞ)
# ==========================================
def parse_forum_makina_detail(article_url, fallback_title, fallback_img, expected_year):
    r = safe_get(article_url)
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
        f"\n=== [FORUM MAKİNA] {MIN_YIL}+ Otomatik Tarama | Mod: {TARAMA_MODU.upper()} ===",
        flush=True,
    )
    eklenen = 0
    base_host = "https://www.forummakina.com.tr"
    onceki_sayfa_imzasi = None
    max_sayfa = 1 if TEST_MODU else MAX_GUVENLIK_SAYFA

    for page in range(1, max_sayfa + 1):
        list_url = f"{base_host}/tr/haberler" if page == 1 else f"{base_host}/tr/haberler?Page={page}"
        print(f"\n[*] Sayfa {page} taranıyor: {list_url}", flush=True)

        try:
            r = safe_get(list_url)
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

            ilk_link = items[0].select_one(".newsShort a[href]") or items[0].find("a", href=True)
            sayfa_imzasi = normalize_url_key(ilk_link["href"]) if ilk_link else ""
            if sayfa_imzasi and sayfa_imzasi == onceki_sayfa_imzasi:
                print("[⏹] Son sayfaya ulaşıldı; tarama sonlandırıldı.", flush=True)
                break
            onceki_sayfa_imzasi = sayfa_imzasi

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
                        print(f"[⏹] {list_year} yılına ulaşıldı; tüm {MIN_YIL}+ haberleri tamamlandı.", flush=True)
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

                ozet = akilli_sektorel_ozet_olustur(detay["baslik"], detay["tam_metin"], "Forum Makina")

                kayit = {
                    "haber_basligi": detay["baslik"],
                    "gorsel": [{"name": detay["uploaded_img_name"]}],
                    "Haber": detay["tam_metin"],
                    "haber_ozeti": ozet,
                    "yayin_tarihi": detay["yayin_tarihi"],
                    "portal": "Forum Makina",
                    "url": article_url,
                }

                if save_news_to_baserow(kayit, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        print("[📍] TEST MODU: 1 örnek haber başarıyla doğrulandı ve eklendi.", flush=True)
                        return eklenen

            time.sleep(0.5)
        except Exception as e:
            print(f"   ⚠️ Sayfa {page} hatası: {e}", flush=True)
            break

    if TEST_MODU and eklenen == 0:
        print("[📍] TEST MODU: 1. sayfada eklenecek yeni kayıt bulunamadı.", flush=True)
    return eklenen

# ==========================================
# SİTE 2: MAKİNA MARKET (DOĞRULANMIŞ)
# ==========================================
def parse_makina_market_detail(article_url, fallback_title, fallback_img, fallback_date):
    r = safe_get(article_url)
    if r.status_code != 200:
        print(f"   ⚠️ Detay sayfası açılamadı (Kod {r.status_code}): {article_url}", flush=True)
        return None

    soup = BeautifulSoup(r.content, "html.parser")

    h1_el = soup.select_one("div.cs-entry__header h1.cs-entry__title") or soup.select_one("h1.cs-entry__title")
    baslik = re.sub(r"\s+", " ", h1_el.get_text(" ", strip=True)).strip() if h1_el else fallback_title

    yayin_tarihi = fallback_date
    header_date_el = soup.select_one("div.cs-entry__header-info div.cs-meta-date") or soup.select_one("div.cs-meta-date")
    if header_date_el:
        parsed_dt = parse_turkish_date(header_date_el.get_text(" ", strip=True))
        if parsed_dt:
            yayin_tarihi = parsed_dt

    if not yayin_tarihi:
        print(f"   ⚠️ Gerçek yayın tarihi okunamadı, atlandı: {baslik[:50]}", flush=True)
        return None

    yil = extract_year(yayin_tarihi)
    if yil is None or yil < MIN_YIL:
        return {"skip_old": True, "year": yil}

    img_url = ""
    hero_img = soup.select_one("figure.cs-entry__overlay-bg img") or soup.select_one("div.cs-entry__header img")
    if hero_img:
        cand = (hero_img.get("src") or hero_img.get("data-src") or "").strip()
        if is_valid_web_img(cand):
            img_url = safe_url(cand, "https://makina-market.com.tr")

    if not img_url:
        og_img = soup.find("meta", property="og:image")
        if og_img and og_img.get("content") and is_valid_web_img(og_img["content"]):
            img_url = safe_url(og_img["content"], "https://makina-market.com.tr")

    if not img_url and fallback_img:
        img_url = safe_url(fallback_img, "https://makina-market.com.tr")

    entry_content = soup.select_one("div.entry-content")
    if not entry_content:
        print(f"   ⚠️ div.entry-content bulunamadı: {article_url}", flush=True)
        return None

    for junk in entry_content.select("script, style, iframe, figure, .sharedaddy, .jp-relatedposts, .related-posts"):
        junk.decompose()

    paragraflar = []
    seen = set()
    for tag in entry_content.find_all(["p", "h2", "h3", "h4", "li"]):
        links = tag.find_all("a", href=True)
        txt = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()
        if not txt or len(txt) < 10:
            continue
        if links:
            link_len = sum(len(a.get_text(strip=True)) for a in links)
            if len(txt) > 0 and (link_len / len(txt)) >= 0.75:
                continue
        if txt not in seen:
            seen.add(txt)
            paragraflar.append(txt)

    tam_metin = "\n\n".join(paragraflar)
    if len(tam_metin) < 150:
        print(f"   ⚠️ Gövde metni eksik/çok kısa ({len(tam_metin)} krk), atlandı: {baslik[:50]}", flush=True)
        return None

    uploaded_img_name, _ = download_and_upload_image(img_url, article_url)
    if not uploaded_img_name:
        print(f"   ⚠️ Kapak görseli indirilemedi, kayıt atlandı: {baslik[:50]}", flush=True)
        return None

    print(f"   📅 Tarih okundu: {yayin_tarihi}", flush=True)
    return {
        "baslik": baslik,
        "tam_metin": tam_metin,
        "uploaded_img_name": uploaded_img_name,
        "yayin_tarihi": yayin_tarihi,
    }

def scrape_makina_market(hafiza):
    print(
        f"\n=== [MAKİNA MARKET] {MIN_YIL}+ Otomatik Tarama | Mod: {TARAMA_MODU.upper()} ===",
        flush=True,
    )
    eklenen = 0
    base_url = "https://makina-market.com.tr/category/haberler/"
    onceki_sayfa_imzasi = None
    max_sayfa = 1 if TEST_MODU else MAX_GUVENLIK_SAYFA

    for page in range(1, max_sayfa + 1):
        list_url = base_url if page == 1 else urljoin(base_url, f"page/{page}/")
        print(f"\n[*] Sayfa {page} taranıyor: {list_url}", flush=True)

        try:
            r = safe_get(list_url)
            if r.status_code != 200:
                print(f"[-] Liste sayfası erişim kodu: {r.status_code} (Arşiv sonu)", flush=True)
                break

            soup = BeautifulSoup(r.content, "html.parser")
            main_area = soup.select_one("div.cs-posts-area__main")
            if not main_area:
                print("[-] div.cs-posts-area__main bulunamadı.", flush=True)
                break

            articles = main_area.select("article.cs-entry")
            print(f"[+] Sayfa {page}: {len(articles)} haber kartı bulundu.", flush=True)
            if not articles:
                break

            ilk_a = articles[0].select_one("h2.cs-entry__title a[href]")
            sayfa_imzasi = normalize_url_key(ilk_a["href"]) if ilk_a else ""
            if sayfa_imzasi and sayfa_imzasi == onceki_sayfa_imzasi:
                print("[⏹] Son sayfaya ulaşıldı; tarama sonlandırıldı.", flush=True)
                break
            onceki_sayfa_imzasi = sayfa_imzasi

            eski_sayac = 0
            for art in articles:
                title_a = art.select_one("h2.cs-entry__title a[href]")
                if not title_a:
                    continue

                baslik = re.sub(r"\s+", " ", title_a.get_text(" ", strip=True)).strip()
                article_url = safe_url(title_a["href"], "https://makina-market.com.tr")
                url_key = normalize_url_key(article_url)

                date_el = art.select_one("div.cs-meta-date")
                list_date = parse_turkish_date(date_el.get_text(" ", strip=True)) if date_el else None
                list_year = extract_year(list_date) if list_date else None

                if list_year is not None and list_year < MIN_YIL:
                    eski_sayac += 1
                    if eski_sayac >= 3:
                        print(f"[⏹] {list_year} yılına ulaşıldı; tüm {MIN_YIL}+ haberleri tamamlandı.", flush=True)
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

                thumb_img = art.select_one("div.cs-overlay-background img")
                thumb_url = safe_url(thumb_img["src"], "https://makina-market.com.tr") if (thumb_img and thumb_img.get("src")) else ""

                detay = parse_makina_market_detail(article_url, baslik, thumb_url, list_date)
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

                ozet = akilli_sektorel_ozet_olustur(detay["baslik"], detay["tam_metin"], "Makina Market")

                kayit = {
                    "haber_basligi": detay["baslik"],
                    "gorsel": [{"name": detay["uploaded_img_name"]}],
                    "Haber": detay["tam_metin"],
                    "haber_ozeti": ozet,
                    "yayin_tarihi": detay["yayin_tarihi"],
                    "portal": "Makina Market",
                    "url": article_url,
                }

                if save_news_to_baserow(kayit, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        print("[📍] TEST MODU: 1 örnek haber başarıyla doğrulandı ve eklendi.", flush=True)
                        return eklenen

            time.sleep(0.5)
        except Exception as e:
            print(f"   ⚠️ Sayfa {page} hatası: {e}", flush=True)
            break

    if TEST_MODU and eklenen == 0:
        print("[📍] TEST MODU: 1. sayfada eklenecek yeni kayıt bulunamadı.", flush=True)
    return eklenen

# ==========================================
# SİTE 3: İSTİF MATERIAL HANDLING (KÜMÜLATİF 2025 KESİCİLİ)
# ==========================================
def parse_istif_mh_detail(article_url, fallback_title, fallback_img, fallback_date):
    r = safe_get(article_url)
    if r.status_code != 200:
        print(f"   ⚠️ Detay sayfası açılamadı (Kod {r.status_code}): {article_url}", flush=True)
        return None

    soup = BeautifulSoup(r.content, "html.parser")
    article_box = soup.select_one("article.kanews-article") or soup

    h1_el = article_box.select_one("h1.kanews-article-title .kanews-article-title-inner") or article_box.select_one("h1.kanews-article-title")
    baslik = re.sub(r"\s+", " ", h1_el.get_text(" ", strip=True)).strip() if h1_el else fallback_title

    yayin_tarihi = fallback_date
    time_el = article_box.select_one("time.entry-date") or article_box.select_one("span.posted-on time")
    if time_el:
        for cand in [time_el.get_text(" ", strip=True), time_el.get("datetime", "")]:
            parsed_dt = parse_turkish_date(cand)
            if parsed_dt:
                yayin_tarihi = parsed_dt
                break

    if not yayin_tarihi:
        print(f"   ⚠️ Gerçek yayın tarihi okunamadı, atlandı: {baslik[:50]}", flush=True)
        return None

    yil = extract_year(yayin_tarihi)
    if yil is None or yil < MIN_YIL:
        print(f"   ⏭️ Eski tarihli haber ({yayin_tarihi}): {baslik[:45]}", flush=True)
        return {"skip_old": True, "year": yil}

    img_url = ""
    thumb_el = article_box.select_one("div.kanews-article-thumbnail img")
    if thumb_el:
        cand = (thumb_el.get("src") or thumb_el.get("data-src") or thumb_el.get("data-lazy-src") or "").strip()
        if is_valid_web_img(cand):
            img_url = safe_url(cand, "https://istifmaterialhandling.com")

    if not img_url:
        og_img = soup.find("meta", property="og:image")
        if og_img and og_img.get("content") and is_valid_web_img(og_img["content"]):
            img_url = safe_url(og_img["content"], "https://istifmaterialhandling.com")

    if not img_url and fallback_img:
        img_url = safe_url(fallback_img, "https://istifmaterialhandling.com")

    content_inner = article_box.select_one("div.entry-content-inner") or article_box.select_one("div.entry-content")
    if not content_inner:
        print(f"   ⚠️ div.entry-content-inner bulunamadı: {article_url}", flush=True)
        return None

    for junk in content_inner.select("#related-articles, aside.kanews-related-inline, #newsletter, .kanews-newsletter-box, script, style, iframe, figure, .kanews-popup"):
        junk.decompose()

    paragraflar = []
    seen = set()
    for tag in content_inner.find_all(["p", "h2", "h3", "h4", "li"]):
        links = tag.find_all("a", href=True)
        txt = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()
        if not txt or len(txt) < 10:
            continue
        if links:
            link_len = sum(len(a.get_text(strip=True)) for a in links)
            if len(txt) > 0 and (link_len / len(txt)) >= 0.75:
                continue
        if txt not in seen:
            seen.add(txt)
            paragraflar.append(txt)

    tam_metin = "\n\n".join(paragraflar)
    if len(tam_metin) < 150:
        print(f"   ⚠️ Gövde metni eksik/çok kısa ({len(tam_metin)} krk), atlandı: {baslik[:50]}", flush=True)
        return None

    uploaded_img_name, _ = download_and_upload_image(img_url, "")
    if not uploaded_img_name and fallback_img and fallback_img != img_url:
        uploaded_img_name, _ = download_and_upload_image(fallback_img, "")

    if not uploaded_img_name:
        print(f"   ⚠️ Kapak görseli indirilemedi ({img_url}), kayıt atlandı: {baslik[:50]}", flush=True)
        return None

    print(f"   📅 Tarih okundu: {yayin_tarihi}", flush=True)
    return {
        "baslik": baslik,
        "tam_metin": tam_metin,
        "uploaded_img_name": uploaded_img_name,
        "yayin_tarihi": yayin_tarihi,
    }

def scrape_istif_mh(hafiza):
    print(
        f"\n=== [İSTİF MATERIAL HANDLING] {MIN_YIL}+ Otomatik Tarama | Mod: {TARAMA_MODU.upper()} ===",
        flush=True,
    )
    eklenen = 0
    base_url = "https://istifmaterialhandling.com/category/haber/"
    onceki_sayfa_imzasi = None
    max_sayfa = 1 if TEST_MODU else MAX_GUVENLIK_SAYFA
    kumulatif_eski_sayac = 0

    for page in range(1, max_sayfa + 1):
        list_url = base_url if page == 1 else urljoin(base_url, f"page/{page}/")
        print(f"\n[*] Sayfa {page} taranıyor: {list_url}", flush=True)

        try:
            r = safe_get(list_url)
            if r.status_code != 200:
                print(f"[-] Liste sayfası erişim kodu: {r.status_code} (Arşiv sonu)", flush=True)
                break

            soup = BeautifulSoup(r.content, "html.parser")
            list_container = soup.select_one("div.row[kanews-data-load-more]") or soup.select_one("div.kanews-posts-style-3 div.row")
            if not list_container:
                print("[-] Haber listesi bloğu bulunamadı.", flush=True)
                break

            items = list_container.select("div.kanews-post-item")
            print(f"[+] Sayfa {page}: {len(items)} haber kartı bulundu.", flush=True)
            if not items:
                break

            ilk_link = items[0].select_one("a.kanews-post-href[href]") or items[0].select_one("h3.kanews-post-headline a[href]")
            sayfa_imzasi = normalize_url_key(ilk_link["href"]) if ilk_link else ""
            if sayfa_imzasi and sayfa_imzasi == onceki_sayfa_imzasi:
                print("[⏹] Son sayfaya ulaşıldı; tarama sonlandırıldı.", flush=True)
                break
            onceki_sayfa_imzasi = sayfa_imzasi

            for item in items:
                link_a = item.select_one("a.kanews-post-href[href]") or item.select_one("h3.kanews-post-headline a[href]")
                if not link_a:
                    continue
                article_url = safe_url(link_a["href"], "https://istifmaterialhandling.com")
                url_key = normalize_url_key(article_url)

                headline_el = item.select_one("h3.kanews-post-headline")
                baslik = (
                    re.sub(r"\s+", " ", headline_el.get_text(" ", strip=True)).strip()
                    if headline_el
                    else (link_a.get("aria-label") or "").strip()
                )
                if not baslik:
                    continue

                list_date = parse_turkish_date(item.get_text(" ", strip=True))
                list_year = extract_year(list_date) if list_date else None

                if list_year is not None and list_year < MIN_YIL:
                    kumulatif_eski_sayac += 1
                    print(f"   ⏭️ Eski tarihli kart ({list_date}) [{kumulatif_eski_sayac}/5]: {baslik[:45]}", flush=True)
                    if kumulatif_eski_sayac >= 5:
                        print(f"[⏹] {list_year} arşivine girildi; tüm {MIN_YIL}+ haberleri tamamlandı.", flush=True)
                        return eklenen
                    continue

                if url_key in hafiza["url_keys"]:
                    continue
                if benzer_haber_var_mi(baslik, hafiza):
                    print(f"   🔁 Benzer haber atlandı (diğer sitede var): {baslik[:50]}", flush=True)
                    hafiza["url_keys"].add(url_key)
                    continue

                cop_mu, sebep = reklam_veya_cop_mu(baslik, "", article_url)
                if cop_mu:
                    print(f"   🚫 Filtrelendi ({sebep}): {baslik[:50]}", flush=True)
                    continue

                thumb_img = item.select_one("div.kanews-post-thumb img")
                thumb_url = safe_url(thumb_img["src"], "https://istifmaterialhandling.com") if (thumb_img and thumb_img.get("src")) else ""

                detay = parse_istif_mh_detail(article_url, baslik, thumb_url, list_date)
                if not detay:
                    continue
                if detay.get("skip_old"):
                    kumulatif_eski_sayac += 1
                    if kumulatif_eski_sayac >= 5:
                        print(f"[⏹] {detay.get('year')} arşivine girildi; tarama durduruldu.", flush=True)
                        return eklenen
                    continue

                cop_mu_detay, sebep_detay = reklam_veya_cop_mu(detay["baslik"], detay["tam_metin"], article_url)
                if cop_mu_detay:
                    print(f"   🚫 Detay filtrelendi ({sebep_detay}): {detay['baslik'][:50]}", flush=True)
                    continue

                ozet = akilli_sektorel_ozet_olustur(detay["baslik"], detay["tam_metin"], "İstif MH")

                kayit = {
                    "haber_basligi": detay["baslik"],
                    "gorsel": [{"name": detay["uploaded_img_name"]}],
                    "Haber": detay["tam_metin"],
                    "haber_ozeti": ozet,
                    "yayin_tarihi": detay["yayin_tarihi"],
                    "portal": "İstif MH",
                    "url": article_url,
                }

                if save_news_to_baserow(kayit, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        print("[📍] TEST MODU: 1 örnek haber başarıyla doğrulandı ve eklendi.", flush=True)
                        return eklenen

            time.sleep(0.5)
        except Exception as e:
            print(f"   ⚠️ Sayfa {page} hatası: {e}", flush=True)
            break

    if TEST_MODU and eklenen == 0:
        print("[📍] TEST MODU: 1. sayfada eklenecek yeni kayıt bulunamadı.", flush=True)
    return eklenen

# ==========================================
# SİTE 4: FORMEN DERGİSİ (DOĞRULANMIŞ)
# ==========================================
def parse_formen_dergisi_detail(article_url, fallback_title, fallback_img, fallback_date):
    r = safe_get(article_url)
    if r.status_code != 200:
        print(f"   ⚠️ Detay sayfası açılamadı (Kod {r.status_code}): {article_url}", flush=True)
        return None

    soup = BeautifulSoup(r.content, "html.parser")

    h1_el = soup.select_one("h1.tdb-title-text") or soup.select_one("h1.entry-title")
    baslik = re.sub(r"\s+", " ", h1_el.get_text(" ", strip=True)).strip() if h1_el else fallback_title

    yayin_tarihi = fallback_date
    time_el = soup.select_one("div.tdb_single_date time.entry-date") or soup.select_one("time.entry-date")
    if time_el:
        for cand in [time_el.get_text(" ", strip=True), time_el.get("datetime", "")]:
            parsed_dt = parse_turkish_date(cand)
            if parsed_dt:
                yayin_tarihi = parsed_dt
                break

    if not yayin_tarihi:
        print(f"   ⚠️ Gerçek yayın tarihi okunamadı, atlandı: {baslik[:50]}", flush=True)
        return None

    yil = extract_year(yayin_tarihi)
    if yil is None or yil < MIN_YIL:
        print(f"   ⏭️ Eski tarihli haber ({yayin_tarihi}): {baslik[:45]}", flush=True)
        return {"skip_old": True, "year": yil}

    img_url = ""
    modal_a = soup.select_one("div.tdb_single_featured_image a.td-modal-image[href]")
    if modal_a and is_valid_web_img(modal_a["href"]):
        img_url = safe_url(modal_a["href"], "https://formendergisi.com")

    if not img_url:
        feat_img = soup.select_one("div.tdb_single_featured_image img")
        if feat_img:
            cand = (feat_img.get("src") or feat_img.get("data-src") or "").strip()
            if is_valid_web_img(cand):
                img_url = safe_url(cand, "https://formendergisi.com")

    if not img_url:
        og_img = soup.find("meta", property="og:image")
        if og_img and og_img.get("content") and is_valid_web_img(og_img["content"]):
            img_url = safe_url(og_img["content"], "https://formendergisi.com")

    if not img_url and fallback_img:
        img_url = safe_url(fallback_img, "https://formendergisi.com")

    content_inner = soup.select_one("div.tdb_single_content div.tdb-block-inner") or soup.select_one("div.td-post-content")
    if not content_inner:
        print(f"   ⚠️ div.tdb_single_content bulunamadı: {article_url}", flush=True)
        return None

    for junk in content_inner.select("figure, .wp-caption, .td-a-ad, .tdb_single_tags, .tdb_single_post_share, #comments, script, style, iframe"):
        junk.decompose()

    paragraflar = []
    seen = set()
    for tag in content_inner.find_all(["p", "h2", "h3", "h4", "li"]):
        links = tag.find_all("a", href=True)
        txt = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()
        if not txt or len(txt) < 10:
            continue
        if links:
            link_len = sum(len(a.get_text(strip=True)) for a in links)
            if len(txt) > 0 and (link_len / len(txt)) >= 0.75:
                continue
        if txt not in seen:
            seen.add(txt)
            paragraflar.append(txt)

    tam_metin = "\n\n".join(paragraflar)
    if len(tam_metin) < 150:
        print(f"   ⚠️ Gövde metni eksik/çok kısa ({len(tam_metin)} krk), atlandı: {baslik[:50]}", flush=True)
        return None

    uploaded_img_name, _ = download_and_upload_image(img_url, article_url)
    if not uploaded_img_name and fallback_img and fallback_img != img_url:
        uploaded_img_name, _ = download_and_upload_image(fallback_img, article_url)

    if not uploaded_img_name:
        print(f"   ⚠️ Kapak görseli indirilemedi ({img_url}), kayıt atlandı: {baslik[:50]}", flush=True)
        return None

    print(f"   📅 Tarih okundu: {yayin_tarihi}", flush=True)
    return {
        "baslik": baslik,
        "tam_metin": tam_metin,
        "uploaded_img_name": uploaded_img_name,
        "yayin_tarihi": yayin_tarihi,
    }

def scrape_formen_dergisi(hafiza):
    print(
        f"\n=== [FORMEN DERGİSİ] {MIN_YIL}+ Otomatik Tarama | Mod: {TARAMA_MODU.upper()} ===",
        flush=True,
    )
    eklenen = 0
    base_url = "https://formendergisi.com/haber/"
    onceki_sayfa_imzasi = None
    max_sayfa = 1 if TEST_MODU else MAX_GUVENLIK_SAYFA

    for page in range(1, max_sayfa + 1):
        list_url = base_url if page == 1 else urljoin(base_url, f"page/{page}/")
        print(f"\n[*] Sayfa {page} taranıyor: {list_url}", flush=True)

        try:
            r = safe_get(list_url)
            if r.status_code != 200:
                print(f"[-] Liste sayfası erişim kodu: {r.status_code} (Arşiv sonu)", flush=True)
                break

            soup = BeautifulSoup(r.content, "html.parser")
            loop_container = soup.select_one("div.tdb_loop div.tdb-block-inner") or soup.select_one("div.tdb_loop")
            if not loop_container:
                print("[-] div.tdb_loop alanı bulunamadı.", flush=True)
                break

            cards = loop_container.select("div.tdb_module_loop")
            print(f"[+] Sayfa {page}: {len(cards)} haber kartı bulundu.", flush=True)
            if not cards:
                break

            ilk_a = cards[0].select_one("h3.entry-title a[href]")
            sayfa_imzasi = normalize_url_key(ilk_a["href"]) if ilk_a else ""
            if sayfa_imzasi and sayfa_imzasi == onceki_sayfa_imzasi:
                print("[⏹] Son sayfaya ulaşıldı; tarama sonlandırıldı.", flush=True)
                break
            onceki_sayfa_imzasi = sayfa_imzasi

            eski_sayac = 0
            for card in cards:
                title_a = card.select_one("h3.entry-title a[href]")
                if not title_a:
                    continue

                baslik = re.sub(r"\s+", " ", title_a.get_text(" ", strip=True)).strip()
                article_url = safe_url(title_a["href"], "https://formendergisi.com")
                url_key = normalize_url_key(article_url)

                time_el = card.select_one("time.entry-date")
                list_date = None
                if time_el:
                    for cand in [time_el.get_text(" ", strip=True), time_el.get("datetime", "")]:
                        list_date = parse_turkish_date(cand)
                        if list_date:
                            break
                list_year = extract_year(list_date) if list_date else None

                if list_year is not None and list_year < MIN_YIL:
                    eski_sayac += 1
                    print(f"   ⏭️ Eski tarihli kart ({list_date}): {baslik[:45]}", flush=True)
                    if eski_sayac >= 3:
                        print(f"[⏹] {list_year} yılına ulaşıldı; tüm {MIN_YIL}+ haberleri tamamlandı.", flush=True)
                        return eklenen
                    continue
                eski_sayac = 0

                if url_key in hafiza["url_keys"]:
                    continue
                if benzer_haber_var_mi(baslik, hafiza):
                    print(f"   🔁 Benzer haber atlandı (diğer sitede var): {baslik[:50]}", flush=True)
                    hafiza["url_keys"].add(url_key)
                    continue

                cop_mu, sebep = reklam_veya_cop_mu(baslik, "", article_url)
                if cop_mu:
                    print(f"   🚫 Filtrelendi ({sebep}): {baslik[:50]}", flush=True)
                    continue

                thumb_span = card.select_one("span.entry-thumb")
                thumb_url = ""
                if thumb_span:
                    raw_thumb = (thumb_span.get("data-img-url") or "").strip()
                    if not raw_thumb and thumb_span.get("style"):
                        m_bg = re.search(r"url\(['\"]?(.*?)['\"]?\)", thumb_span["style"])
                        if m_bg:
                            raw_thumb = m_bg.group(1).strip()
                    if raw_thumb:
                        thumb_url = safe_url(raw_thumb, "https://formendergisi.com")

                detay = parse_formen_dergisi_detail(article_url, baslik, thumb_url, list_date)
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

                ozet = akilli_sektorel_ozet_olustur(detay["baslik"], detay["tam_metin"], "Formen Dergisi")

                kayit = {
                    "haber_basligi": detay["baslik"],
                    "gorsel": [{"name": detay["uploaded_img_name"]}],
                    "Haber": detay["tam_metin"],
                    "haber_ozeti": ozet,
                    "yayin_tarihi": detay["yayin_tarihi"],
                    "portal": "Formen Dergisi",
                    "url": article_url,
                }

                if save_news_to_baserow(kayit, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        print("[📍] TEST MODU: 1 örnek haber başarıyla doğrulandı ve eklendi.", flush=True)
                        return eklenen

            time.sleep(0.5)
        except Exception as e:
            print(f"   ⚠️ Sayfa {page} hatası: {e}", flush=True)
            break

    if TEST_MODU and eklenen == 0:
        print("[📍] TEST MODU: 1. sayfada eklenecek yeni kayıt bulunamadı.", flush=True)
    return eklenen

# ==========================================
# SİTE 5 & 6: APA YAYINCILIK ORTAK MOTOR (LHT + MADEN VE OCAK)
# ==========================================
def parse_apa_newsplus_detail(article_url, fallback_title, fallback_img, fallback_date, host_root, category_url):
    apa_headers = {**HEADERS, "Referer": category_url}
    r = safe_get(article_url, headers=apa_headers, timeout=40, retries=4, cooldown=6.0)
    if r.status_code != 200:
        print(f"   ⚠️ Detay sayfası açılamadı (Kod {r.status_code}): {article_url}", flush=True)
        return None

    soup = BeautifulSoup(r.content, "html.parser")
    article_box = soup.select_one("article.main-article") or soup

    h1_el = article_box.select_one("h1.entry-title")
    baslik = re.sub(r"\s+", " ", h1_el.get_text(" ", strip=True)).strip() if h1_el else fallback_title

    yayin_tarihi = fallback_date
    time_el = article_box.select_one("time.entry-date") or article_box.select_one("span.posted-on time")
    if time_el:
        for cand in [time_el.get("datetime", ""), time_el.get_text(" ", strip=True)]:
            parsed_dt = parse_turkish_date(cand)
            if parsed_dt:
                yayin_tarihi = parsed_dt
                break

    if not yayin_tarihi:
        print(f"   ⚠️ Gerçek yayın tarihi okunamadı, atlandı: {baslik[:50]}", flush=True)
        return None

    yil = extract_year(yayin_tarihi)
    if yil is None or yil < MIN_YIL:
        print(f"   ⏭️ Eski tarihli haber ({yayin_tarihi}): {baslik[:45]}", flush=True)
        return {"skip_old": True, "year": yil}

    img_url = ""
    thumb_el = article_box.select_one("div.single-post-thumb img")
    if thumb_el:
        cand = (thumb_el.get("src") or thumb_el.get("data-src") or "").strip()
        if is_valid_web_img(cand):
            img_url = safe_url(cand, host_root)

    if not img_url:
        og_img = soup.find("meta", property="og:image")
        if og_img and og_img.get("content") and is_valid_web_img(og_img["content"]):
            img_url = safe_url(og_img["content"], host_root)

    if not img_url and fallback_img:
        img_url = safe_url(fallback_img, host_root)

    content_body = article_box.select_one("div.entry-content.articlebody") or article_box.select_one("div.entry-content")
    if not content_body:
        print(f"   ⚠️ div.entry-content.articlebody bulunamadı: {article_url}", flush=True)
        return None

    for junk in content_body.select("figure, .wp-caption, script, style, iframe"):
        junk.decompose()

    paragraflar = []
    seen = set()
    for tag in content_body.find_all(["p", "h2", "h3", "h4", "li"]):
        links = tag.find_all("a", href=True)
        txt = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()
        if not txt or len(txt) < 10:
            continue
        if links:
            link_len = sum(len(a.get_text(strip=True)) for a in links)
            if len(txt) > 0 and (link_len / len(txt)) >= 0.75:
                continue
        if txt not in seen:
            seen.add(txt)
            paragraflar.append(txt)

    tam_metin = "\n\n".join(paragraflar)
    if len(tam_metin) < 150:
        print(f"   ⚠️ Gövde metni eksik/çok kısa ({len(tam_metin)} krk), atlandı: {baslik[:50]}", flush=True)
        return None

    uploaded_img_name, _ = download_and_upload_image(img_url, article_url, timeout=40)
    if not uploaded_img_name and fallback_img and fallback_img != img_url:
        uploaded_img_name, _ = download_and_upload_image(fallback_img, article_url, timeout=40)

    if not uploaded_img_name:
        print(f"   ⚠️ Kapak görseli indirilemedi ({img_url}), kayıt atlandı: {baslik[:50]}", flush=True)
        return None

    print(f"   📅 Tarih okundu: {yayin_tarihi}", flush=True)
    return {
        "baslik": baslik,
        "tam_metin": tam_metin,
        "uploaded_img_name": uploaded_img_name,
        "yayin_tarihi": yayin_tarihi,
    }

def scrape_apa_newsplus_from_rss(hafiza, base_url, host_root, portal_name):
    feed_url = urljoin(base_url, "feed/")
    print(f"\n[*] {portal_name} RSS yedeği deneniyor: {feed_url}", flush=True)
    eklenen = 0
    try:
        r = safe_get(feed_url, timeout=40, retries=3, cooldown=6.0)
        if r.status_code != 200:
            print(f"[-] RSS erişim kodu: {r.status_code}", flush=True)
            return 0

        root = ET.fromstring(r.content)
        items = root.findall(".//item")
        print(f"[+] RSS akışında {len(items)} haber bulundu.", flush=True)

        for item in items:
            title_el = item.find("title")
            link_el = item.find("link")
            pub_el = item.find("pubDate")
            if title_el is None or link_el is None:
                continue

            baslik = re.sub(r"\s+", " ", (title_el.text or "")).strip()
            article_url = safe_url((link_el.text or "").strip(), host_root)
            url_key = normalize_url_key(article_url)

            list_date = None
            if pub_el is not None and pub_el.text:
                try:
                    list_date = parsedate_to_datetime(pub_el.text.strip()).strftime("%Y-%m-%d")
                except Exception:
                    list_date = parse_turkish_date(pub_el.text)

            list_year = extract_year(list_date) if list_date else None
            if list_year is not None and list_year < MIN_YIL:
                break

            if url_key in hafiza["url_keys"]:
                continue
            if benzer_haber_var_mi(baslik, hafiza):
                print(f"   🔁 Benzer haber atlandı (diğer sitede var): {baslik[:50]}", flush=True)
                hafiza["url_keys"].add(url_key)
                continue

            cop_mu, sebep = reklam_veya_cop_mu(baslik, "", article_url)
            if cop_mu:
                continue

            detay = parse_apa_newsplus_detail(article_url, baslik, "", list_date, host_root, base_url)
            if not detay or detay.get("skip_old"):
                continue

            ozet = akilli_sektorel_ozet_olustur(detay["baslik"], detay["tam_metin"], portal_name)
            kayit = {
                "haber_basligi": detay["baslik"],
                "gorsel": [{"name": detay["uploaded_img_name"]}],
                "Haber": detay["tam_metin"],
                "haber_ozeti": ozet,
                "yayin_tarihi": detay["yayin_tarihi"],
                "portal": portal_name,
                "url": article_url,
            }
            if save_news_to_baserow(kayit, hafiza):
                eklenen += 1
                if TEST_MODU:
                    return eklenen
            time.sleep(random.uniform(2.0, 3.5))
    except Exception as e:
        print(f"   ⚠️ {portal_name} RSS hatası: {e}", flush=True)
    return eklenen

def scrape_apa_newsplus_site(hafiza, base_url, host_root, portal_name):
    print(
        f"\n=== [{portal_name.upper()}] {MIN_YIL}+ Otomatik Tarama | Mod: {TARAMA_MODU.upper()} ===",
        flush=True,
    )
    eklenen = 0
    onceki_sayfa_imzasi = None
    max_sayfa = 1 if TEST_MODU else MAX_GUVENLIK_SAYFA
    apa_headers = {**HEADERS, "Referer": host_root}

    for page in range(1, max_sayfa + 1):
        list_url = base_url if page == 1 else urljoin(base_url, f"page/{page}/")
        print(f"\n[*] Sayfa {page} taranıyor: {list_url}", flush=True)

        try:
            r = safe_get(list_url, headers=apa_headers, timeout=40, retries=4, cooldown=6.0)
            if r.status_code != 200:
                print(f"[-] Liste sayfası erişim kodu: {r.status_code} (Arşiv sonu)", flush=True)
                break

            soup = BeautifulSoup(r.content, "html.parser")
            content_area = soup.select_one("div#content") or soup
            articles = content_area.select("article.entry-list")
            print(f"[+] Sayfa {page}: {len(articles)} haber kartı bulundu.", flush=True)
            if not articles:
                break

            ilk_a = articles[0].select_one("h2.entry-title a[href]")
            sayfa_imzasi = normalize_url_key(ilk_a["href"]) if ilk_a else ""
            if sayfa_imzasi and sayfa_imzasi == onceki_sayfa_imzasi:
                print("[⏹] Son sayfaya ulaşıldı; tarama sonlandırıldı.", flush=True)
                break
            onceki_sayfa_imzasi = sayfa_imzasi

            eski_sayac = 0
            for art in articles:
                title_a = art.select_one("h2.entry-title a[href]")
                if not title_a:
                    continue

                baslik = re.sub(r"\s+", " ", title_a.get_text(" ", strip=True)).strip()
                article_url = safe_url(title_a["href"], host_root)
                url_key = normalize_url_key(article_url)

                time_el = art.select_one("time.entry-date")
                list_date = None
                if time_el:
                    for cand in [time_el.get("datetime", ""), time_el.get_text(" ", strip=True)]:
                        list_date = parse_turkish_date(cand)
                        if list_date:
                            break
                list_year = extract_year(list_date) if list_date else None

                if list_year is not None and list_year < MIN_YIL:
                    eski_sayac += 1
                    print(f"   ⏭️ Eski tarihli kart ({list_date}): {baslik[:45]}", flush=True)
                    if eski_sayac >= 3:
                        print(f"[⏹] {list_year} yılına ulaşıldı; tüm {MIN_YIL}+ haberleri tamamlandı.", flush=True)
                        return eklenen
                    continue
                eski_sayac = 0

                if url_key in hafiza["url_keys"]:
                    continue
                if benzer_haber_var_mi(baslik, hafiza):
                    print(f"   🔁 Benzer haber atlandı (diğer sitede var): {baslik[:50]}", flush=True)
                    hafiza["url_keys"].add(url_key)
                    continue

                cop_mu, sebep = reklam_veya_cop_mu(baslik, "", article_url)
                if cop_mu:
                    print(f"   🚫 Filtrelendi ({sebep}): {baslik[:50]}", flush=True)
                    continue

                thumb_img = art.select_one("div.post-thumb img")
                thumb_url = safe_url(thumb_img["src"], host_root) if (thumb_img and thumb_img.get("src")) else ""

                detay = parse_apa_newsplus_detail(article_url, baslik, thumb_url, list_date, host_root, base_url)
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

                ozet = akilli_sektorel_ozet_olustur(detay["baslik"], detay["tam_metin"], portal_name)

                kayit = {
                    "haber_basligi": detay["baslik"],
                    "gorsel": [{"name": detay["uploaded_img_name"]}],
                    "Haber": detay["tam_metin"],
                    "haber_ozeti": ozet,
                    "yayin_tarihi": detay["yayin_tarihi"],
                    "portal": portal_name,
                    "url": article_url,
                }

                if save_news_to_baserow(kayit, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        print("[📍] TEST MODU: 1 örnek haber başarıyla doğrulandı ve eklendi.", flush=True)
                        return eklenen

                time.sleep(random.uniform(2.0, 3.5))

            time.sleep(random.uniform(2.5, 4.0))
        except Exception as e:
            print(f"   ⚠️ Sayfa {page} hatası: {e}", flush=True)
            if page == 1 and eklenen == 0:
                eklenen += scrape_apa_newsplus_from_rss(hafiza, base_url, host_root, portal_name)
            break

    if TEST_MODU and eklenen == 0:
        print("[📍] TEST MODU: 1. sayfada eklenecek yeni kayıt bulunamadı.", flush=True)
    return eklenen

def scrape_lht(hafiza):
    return scrape_apa_newsplus_site(
        hafiza,
        "https://www.lht.com.tr/kategori/haber/",
        "https://www.lht.com.tr/",
        "LHT",
    )

def scrape_maden_ve_ocak(hafiza):
    return scrape_apa_newsplus_site(
        hafiza,
        "https://www.madenveocak.com.tr/kategori/haber/",
        "https://www.madenveocak.com.tr/",
        "Maden ve Ocak",
    )

# ==========================================
# MODÜLER SİTE KAYIT DEFTERİ
# ==========================================
SITES = {
    "forum_makina": scrape_forum_makina,
    "makina_market": scrape_makina_market,
    "istif_mh": scrape_istif_mh,
    "formen_dergisi": scrape_formen_dergisi,
    "lht": scrape_lht,
    "maden_ve_ocak": scrape_maden_ve_ocak,
}

def main():
    print(
        f"🚀 MAKİNEAI HABER BOTU BAŞLIYOR | Hedef: {HEDEF_SITE} | Mod: {TARAMA_MODU.upper()}",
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
