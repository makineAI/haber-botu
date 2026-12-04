import os
import requests
import time
import re
from difflib import SequenceMatcher
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from urllib.parse import urljoin, urlparse
from datetime import datetime

load_dotenv()

# ==========================================
# AYARLAR (BASEROW & GÜNLÜK OTOMATİK MOD)
# ==========================================
BASEROW_TOKEN = os.environ.get("BASEROW_TOKEN")
BASEROW_TABLE_ID = "1197624"
HEDEF_YIL = datetime.now().year
TEST_MODU = False
MAX_PAGES_PER_SITE = 45
MAKINA_MARKET_GORSEL_GUNCELLE = False  # Eski görselleri tek sefer güncelledikten sonra False kalmalı

if not BASEROW_TOKEN:
    print("❌ HATA: BASEROW_TOKEN bulunamadı!")
    exit()

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}

AYLAR = {
    "ocak": "01", "şubat": "02", "mart": "03", "nisan": "04",
    "mayıs": "05", "haziran": "06", "temmuz": "07", "ağustos": "08",
    "eylül": "09", "ekim": "10", "kasım": "11", "aralık": "12",
    "oca": "01", "şub": "02", "mar": "03", "nis": "04",
    "may": "05", "haz": "06", "tem": "07", "ağu": "08",
    "eyl": "09", "eki": "10", "kas": "11", "ara": "12",
}

# ==========================================
# TARİH ÇÖZÜMLEYİCİ
# ==========================================
def format_date(date_str, allow_year_only_fallback=False):
    if not date_str:
        return None
    date_str = re.sub(r"\s+", " ", str(date_str)).strip()
    bugun = datetime.now().strftime("%Y-%m-%d")

    iso_match = re.search(r"\b(20\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b", date_str)
    if iso_match:
        return f"{iso_match.group(1)}-{iso_match.group(2)}-{iso_match.group(3)}"

    num_match = re.search(r"\b(0?[1-9]|[12]\d|3[01])[./-](0?[1-9]|1[012])[./-](20\d{2})\b", date_str)
    if num_match:
        return f"{num_match.group(3)}-{num_match.group(2).zfill(2)}-{num_match.group(1).zfill(2)}"

    low = date_str.lower()
    year_match = re.search(r"\b(20\d{2})\b", low)
    if not year_match:
        return None
    year = year_match.group(1)

    month = None
    for ay_adi, ay_no in AYLAR.items():
        if re.search(rf"\b{ay_adi}\b", low):
            month = ay_no
            break

    if month:
        without_year = re.sub(rf"\b{year}\b", " ", low)
        day_match = re.search(r"\b(0?[1-9]|[12]\d|3[01])\b", without_year)
        if day_match:
            day = day_match.group(1).zfill(2)
            return f"{year}-{month}-{day}"

    if allow_year_only_fallback and int(year) == HEDEF_YIL:
        return bugun

    return None

def gercek_tarihi_bul(raw_candidate="", soup=None, container_selector=None):
    parsed = format_date(raw_candidate, allow_year_only_fallback=False)
    if parsed:
        return parsed

    if soup:
        for prop in ["article:published_time", "og:published_time", "pubdate", "date"]:
            meta = soup.find("meta", property=prop) or soup.find("meta", attrs={"name": prop})
            if meta and meta.get("content"):
                parsed = format_date(meta["content"], allow_year_only_fallback=False)
                if parsed:
                    return parsed

        for t in soup.find_all("time"):
            for cand in [t.get_text(" ", strip=True), t.get("datetime", ""), t.get("title", "")]:
                parsed = format_date(cand, allow_year_only_fallback=False)
                if parsed:
                    return parsed

        for el in soup.select(".date, .tarih, .post-date, .entry-date, .news-date, .cs-meta-date, .td-post-date, .info, .meta"):
            parsed = format_date(el.get_text(" ", strip=True), allow_year_only_fallback=False)
            if parsed:
                return parsed

        target = soup.select_one(container_selector) if container_selector else soup
        if target:
            parsed = format_date(target.get_text(" ", strip=True)[:900], allow_year_only_fallback=False)
            if parsed:
                return parsed

    return format_date(raw_candidate, allow_year_only_fallback=True)

def yil_kontrol(formatted_date):
    if not formatted_date:
        return None
    try:
        return int(formatted_date[:4])
    except Exception:
        return None

# ==========================================
# REKLAM, CANLI YAYIN & MÜKERRER BENZERLİK FİLTRELERİ
# ==========================================
STOPWORDS = {
    "ve", "ile", "için", "bir", "da", "de", "bu", "şu", "o", "en", "daha",
    "gibi", "olarak", "kadar", "sonra", "önce", "yeni", "türkiye", "sektörü",
    "haber", "haberi", "açıkladı", "belirtti", "söyledi", "oldu", "etti",
}

def normalize_title(text):
    if not text:
        return ""
    tr_map = str.maketrans("ÇĞİÖŞÜçğıöşü", "cgiosucgiosu")
    t = text.translate(tr_map).lower()
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()

def tokenize(text):
    return {w for w in normalize_title(text).split() if len(w) > 2 and w not in STOPWORDS}

def reklam_veya_cop_mu(baslik, tam_metin="", link=""):
    b_low = (baslik or "").lower()
    m_low = (tam_metin or "").lower()
    l_low = (link or "").lower()

    if any(x in l_low for x in ["/video/", "utm_source=", "reklam", "sponsor"]) or re.search(r"-\d+v\.htm$", l_low):
        return True, "Video/Reklam URL"

    yasakli_baslik = [
        "canlı yayın", "canlı yayınına", "konuk oldu", "konuk oluyor",
        "sayısı çıktı", "sayımız çıktı", "bayramı tebriği", "bayram tebriği",
        "kutlama mesajı", "vefat", "başsağlığı", "sponsorlu", "ilanıdır",
        "abone olmak için", "çekiliş", "hediye",
    ]
    for kelime in yasakli_baslik:
        if kelime in b_low:
            return True, f"Yasaklı başlık ({kelime})"

    if tam_metin and len(tam_metin.strip()) < 150:
        return True, "Çok kısa içerik"

    if tam_metin and len(tam_metin.strip()) < 350 and "canlı yayını izlemek için" in m_low:
        return True, "Canlı yayın yönlendirmesi"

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

# ==========================================
# KREDİSİZ AKILLI SEKTÖREL ÖZET MOTORU
# ==========================================
def akilli_sektorel_ozet_olustur(baslik, tam_metin, portal):
    if not tam_metin or len(tam_metin.strip()) < 40:
        return f"• {baslik}\n\n📌 Odak Alanı: Genel Sektörel Gelişme ({portal})"

    temiz_metin = re.sub(r"\s+", " ", tam_metin).strip()
    ham_cumleler = re.split(r"(?<=[.!?])\s+", temiz_metin)

    cop_ifadeler = [
        "devamını oku", "tıklayınız", "abone ol", "paylaş", "etiketler",
        "ilgili haberler", "bizi takip edin", "izinsiz olarak kopyalanıp",
        "ayrıca okuyunuz", "ilginizi çekebilir",
    ]

    cumleler = [
        c.strip() for c in ham_cumleler
        if 35 <= len(c.strip()) <= 380 and not any(cop in c.lower() for cop in cop_ifadeler)
    ]

    if not cumleler:
        kisa = temiz_metin[:320].rsplit(" ", 1)[0] + "..."
        return f"• {kisa}\n\n📌 Odak Alanı: Genel Sektörel Gelişme ({portal})"

    anahtar_kelimeler = {
        "forklift": 4, "ekskavatör": 4, "vinç": 4, "loder": 4, "yükleyici": 4,
        "istif": 4, "transpalet": 4, "platform": 3, "dozer": 4, "maden": 4,
        "şantiye": 3, "lojistik": 4, "depo": 4, "antrepo": 4, "beton": 4,
        "santral": 3, "filo": 3, "teslimat": 4, "ihale": 4, "yatırım": 4,
        "fabrika": 4, "osb": 4, "tesis": 4, "üretim": 3, "ihracat": 3,
        "ton": 3, "adet": 3, "milyon": 4, "milyar": 4, "2026": 3, "2027": 4,
    }

    puanli = []
    for idx, cumle in enumerate(cumleler):
        puan = 6 if idx == 0 else (3 if idx == 1 else 0)
        cl = cumle.lower()
        for k, w in anahtar_kelimeler.items():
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

    metin_tumu = (baslik + " " + tam_metin).lower()
    odaklar = []
    if any(k in metin_tumu for k in ["forklift", "istif", "transpalet", "depo", "lojistik", "antrepo"]):
        odaklar.append("İstif & Depo Lojistiği")
    if any(k in metin_tumu for k in ["ekskavatör", "loder", "şantiye", "inşaat", "beton", "maden", "vinç"]):
        odaklar.append("İş Makineleri & Saha Operasyonları")
    if any(k in metin_tumu for k in ["yatırım", "ihracat", "leasing", "finans", "ihale", "pazar", "milyon", "milyar", "fabrika", "osb"]):
        odaklar.append("Yatırım, İhale & Pazar Dinamikleri")

    odak_metni = " | ".join(odaklar) if odaklar else "Genel Sektörel Gelişme"
    return "\n".join(maddeler) + f"\n\n📌 Odak Alanı: {odak_metni} ({portal})"

# ==========================================
# GÖRSEL ÇEKİCİ (HER HABERE KENDİ GÖRSELİ)
# ==========================================
def gecerli_gorsel_mi(url):
    if not url:
        return False
    low = url.lower().strip()
    if low.startswith("data:image") or low.startswith("blob:"):
        return False
    yasakli = ["logo", "icon", "sprite", "avatar", "gravatar", "blank", "1x1", "placeholder", "spinner"]
    return not any(k in low for k in yasakli)

def makina_market_detay_gorseli_bul(inner_soup, base_url, liste_kart=None):
    seciciler = [
        "figure.cs-entry__overlay-bg img",
        ".cs-entry__overlay-bg img",
        ".cs-entry__thumbnail img",
        ".cs-entry__header img",
        ".entry-content img",
        "article img",
    ]
    if inner_soup:
        for sel in seciciler:
            for img in inner_soup.select(sel):
                src = (img.get("src") or img.get("data-src") or img.get("data-lazy-src") or "").strip()
                if not src:
                    continue
                aday = urljoin(base_url, src).split("?")[0]
                if gecerli_gorsel_mi(aday):
                    return aday.replace("http://", "https://")

        og = inner_soup.find("meta", property="og:image")
        if og and og.get("content"):
            aday = urljoin(base_url, og["content"].strip()).split("?")[0]
            if gecerli_gorsel_mi(aday):
                return aday.replace("http://", "https://")

    if liste_kart:
        for sel in [".cs-entry__thumbnail .cs-overlay-background img", ".cs-entry__thumbnail img", "img"]:
            img = liste_kart.select_one(sel)
            if img:
                src = (img.get("src") or img.get("data-src") or img.get("data-lazy-src") or "").strip()
                if src:
                    aday = urljoin(base_url, src).split("?")[0]
                    if gecerli_gorsel_mi(aday):
                        return aday.replace("http://", "https://")
    return ""

# ==========================================
# BASEROW HAFIZA, GÜNCELLEME & KAYIT İŞLEMLERİ
# ==========================================
def get_existing_hafiza():
    hafiza = {"urls": set(), "titles": [], "makina_market_rows": []}
    next_url = f"https://api.baserow.io/api/database/rows/table/{BASEROW_TABLE_ID}/?user_field_names=true&size=200"
    headers = {"Authorization": f"Token {BASEROW_TOKEN}"}
    try:
        while next_url:
            res = requests.get(next_url, headers=headers, timeout=20)
            if res.status_code == 200:
                data = res.json()
                for row in data.get("results", []):
                    row_url = row.get("url") or row.get("URL") or row.get("link")
                    row_title = row.get("haber_basligi") or row.get("Haber Başlığı") or row.get("baslik")
                    portal = str(row.get("portal") or "").strip()
                    if row_url:
                        clean_u = str(row_url).strip()
                        hafiza["urls"].add(clean_u)
                        if portal.lower() == "makina market" and row.get("id"):
                            hafiza["makina_market_rows"].append({
                                "id": row["id"],
                                "url": clean_u,
                                "baslik": str(row_title or ""),
                            })
                    if row_title:
                        hafiza["titles"].append((normalize_title(str(row_title)), tokenize(str(row_title))))
                next_url = data.get("next")
            else:
                break
        print(
            f"📋 Baserow'dan {len(hafiza['urls'])} URL, {len(hafiza['titles'])} başlık "
            f"ve {len(hafiza['makina_market_rows'])} Makina Market kaydı yüklendi."
        )
    except Exception as e:
        print(f"⚠️ Baserow hafıza hatası: {e}")
    return hafiza

def upload_image_to_baserow(img_url):
    if not img_url or not gecerli_gorsel_mi(img_url):
        return None
    try:
        parsed = urlparse(img_url)
        referer_domain = f"{parsed.scheme}://{parsed.netloc}/" if parsed.netloc else img_url
        img_res = requests.get(
            img_url,
            headers={"User-Agent": HEADERS["User-Agent"], "Referer": referer_domain},
            timeout=15,
        )
        if img_res.status_code != 200 or len(img_res.content) < 200:
            return None

        clean_name = img_url.split("/")[-1].split("?")[0]
        if not clean_name.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            clean_name += ".jpg"

        res = requests.post(
            "https://api.baserow.io/api/user-files/upload-file/",
            headers={"Authorization": f"Token {BASEROW_TOKEN}"},
            files={"file": (clean_name, img_res.content)},
            timeout=25,
        )
        if res.status_code in [200, 201]:
            return res.json().get("name")
    except Exception:
        pass
    return None

def guncelle_makina_market_gorselleri(hafiza):
    if not MAKINA_MARKET_GORSEL_GUNCELLE:
        return
    kayitlar = hafiza.get("makina_market_rows", [])
    print(f"\n🖼️ [MAKİNA MARKET GÖRSEL GÜNCELLEME] {len(kayitlar)} kayıt kontrol edilecek...")
    guncellenen = 0
    for idx, kayit in enumerate(kayitlar, start=1):
        link = kayit["url"]
        row_id = kayit["id"]
        try:
            r = requests.get(link, timeout=20, headers=HEADERS)
            if r.status_code != 200:
                continue
            soup = BeautifulSoup(r.content, "html.parser")
            yeni_img_url = makina_market_detay_gorseli_bul(soup, link)
            if not yeni_img_url:
                continue
            uploaded_name = upload_image_to_baserow(yeni_img_url)
            if not uploaded_name:
                continue

            patch_res = requests.patch(
                f"https://api.baserow.io/api/database/rows/table/{BASEROW_TABLE_ID}/{row_id}/?user_field_names=true",
                headers={"Authorization": f"Token {BASEROW_TOKEN}", "Content-Type": "application/json"},
                json={"gorsel": [{"name": uploaded_name}]},
                timeout=20,
            )
            if patch_res.status_code in [200, 201]:
                guncellenen += 1
                print(f"   🖼️ [{idx}/{len(kayitlar)}] Güncellendi (ID:{row_id}): {kayit['baslik'][:45]}...")
                time.sleep(0.3)
        except Exception as e:
            print(f"   ⚠️ Görsel güncelleme hatası (ID:{row_id}): {e}")
    print(f"   📊 Makina Market görsel güncelleme bitti. Güncellenen: {guncellenen}")

def clean_html(soup):
    garbage = [
        ".share", ".twit", "script", "style", "noscript", "iframe",
        ".pk-share-buttons-wrap", "#comments", ".cs-entry__subscribe",
        "#related-articles", ".td-post-sharing", ".tdb_single_tags",
        ".tdb_single_comments", "#newsletter", ".sharedaddy", ".jp-relatedposts",
        ".awac-wrapper", ".td-a-rec", ".related-posts", ".yarpp-related",
        ".inline-related-post", ".article-inline-block",
    ]
    for sel in garbage:
        for tag in soup.select(sel):
            tag.decompose()
    return soup

def is_embedded_news_link_block(tag):
    full_txt = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()
    if not full_txt:
        return True
    low_txt = full_txt.lower()
    if any(low_txt.startswith(p) for p in ["ilgili haber", "ayrıca okuyunuz", "bunu da okuyun", "benzer haber", "okumaya devam et"]):
        return True
    links = tag.find_all("a", href=True)
    if links:
        link_txt_len = sum(len(a.get_text(strip=True)) for a in links)
        if len(full_txt) > 0 and (link_txt_len / len(full_txt)) >= 0.75:
            return True
    return False

def extract_blocks_from_container(content):
    blocks = []
    seen = set()
    for tag in content.find_all(["p", "h2", "h3", "h4", "li"]):
        if is_embedded_news_link_block(tag):
            continue
        txt = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()
        if not txt or len(txt) <= 5:
            continue
        if "izinsiz olarak kopyalanıp" in txt.lower() or "kaynak gösterilmeden kullanılması" in txt.lower():
            continue
        if txt not in seen:
            seen.add(txt)
            blocks.append(txt)
    return blocks

def extract_clean_text(html_content, container_selector, is_santiye=False):
    soup = BeautifulSoup(html_content, "html.parser")
    soup = clean_html(soup)
    content = soup.select_one(container_selector)
    if not content:
        content = soup.find("article") or soup.find(
            "div", class_=re.compile(r"content|post|entry|detay|news-detail|text", re.I)
        )
    if not content:
        return ""

    if is_santiye:
        hr_tag = content.find("hr")
        if hr_tag:
            for sibling in hr_tag.find_next_siblings():
                sibling.decompose()
            hr_tag.decompose()

    blocks = extract_blocks_from_container(content)
    return "\n\n".join(blocks) if blocks else content.get_text(separator="\n\n", strip=True)

def safe_create(fields, hafiza):
    haber_url = fields.get("url", "").strip()
    baslik = fields.get("haber_basligi", "").strip()
    ham_metin = fields.get("Haber", "").strip()
    yayin_tarihi = fields.get("yayin_tarihi")

    if not yayin_tarihi or yil_kontrol(yayin_tarihi) != HEDEF_YIL:
        return False

    if haber_url in hafiza["urls"]:
        return False

    if benzer_haber_var_mi(baslik, hafiza):
        print(f"   🔁 Benzer haber atlandı: {baslik[:48]}...")
        hafiza["urls"].add(haber_url)
        return False

    cop_mu, sebep = reklam_veya_cop_mu(baslik, ham_metin, haber_url)
    if cop_mu:
        print(f"   🚫 Filtrelendi ({sebep}): {baslik[:45]}...")
        hafiza["urls"].add(haber_url)
        return False

    img_url = fields.get("gorsel", "")
    uploaded_name = upload_image_to_baserow(img_url) if img_url else None
    fields["gorsel"] = [{"name": uploaded_name}] if uploaded_name else []

    fields["haber_ozeti"] = akilli_sektorel_ozet_olustur(
        baslik,
        ham_metin,
        fields.get("portal", ""),
    )

    res = requests.post(
        f"https://api.baserow.io/api/database/rows/table/{BASEROW_TABLE_ID}/?user_field_names=true",
        headers={"Authorization": f"Token {BASEROW_TOKEN}", "Content-Type": "application/json"},
        json=fields,
        timeout=20,
    )
    if res.status_code in [200, 201]:
        hafiza["urls"].add(haber_url)
        hafiza["titles"].append((normalize_title(baslik), tokenize(baslik)))
        print(f"   ✅ [{fields['portal']}] [Tarih: {yayin_tarihi}] {baslik[:45]}...")
        time.sleep(0.4)
        return True
    else:
        print(f"   ❌ Kayıt Hatası ({res.status_code}): {res.text[:160]}")
    return False

def get_formen_image(item, inner_soup, base_url):
    img_url = ""
    if inner_soup:
        modal_a = inner_soup.find("a", class_="td-modal-image")
        if modal_a and modal_a.get("href"):
            img_url = modal_a["href"]
        if not img_url:
            meta_og = inner_soup.find("meta", property="og:image")
            if meta_og and meta_og.get("content") and gecerli_gorsel_mi(meta_og["content"]):
                img_url = meta_og["content"]
        if not img_url:
            inner_span = inner_soup.find(attrs={"data-img-url": True})
            if inner_span and inner_span.get("data-img-url"):
                img_url = inner_span["data-img-url"]
        if not img_url:
            for im in inner_soup.select(".tdb_single_featured_image img, .tdb_single_content img, img.entry-thumb"):
                src = im.get("src") or im.get("data-src") or im.get("data-lazy-src")
                if src and gecerli_gorsel_mi(src):
                    img_url = src
                    break
    if not img_url and item:
        vitrin_span = item.find(attrs={"data-img-url": True})
        if vitrin_span and vitrin_span.get("data-img-url"):
            img_url = vitrin_span["data-img-url"]
        elif item.find("img"):
            img_url = item.find("img").get("src")
    if img_url:
        img_url = img_url.split("?")[0].strip()
        if not img_url.startswith("http"):
            img_url = urljoin(base_url, img_url)
        return img_url.replace("http://", "https://")
    return ""

# ==========================================
# 11 SİTE (13 AKIŞ)
# ==========================================

# 1. FORUM MAKİNA
def scrape_forum_makina(hafiza):
    print(f"\n=== [1/13] Tarama: Forum Makina ({HEDEF_YIL}) ===")
    eklenen = 0
    max_p = 1 if TEST_MODU else MAX_PAGES_PER_SITE
    for page in range(1, max_p + 1):
        url = f"https://www.forummakina.com.tr/tr/haberler?page={page}"
        try:
            r = requests.get(url, timeout=15, headers=HEADERS)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.content, "html.parser")
            items = soup.find_all("li", class_="news")
            if not items:
                break

            atlanen = 0
            eski_sayac = 0
            for item in items:
                baslik_div = item.find("div", class_="title")
                a_tag = item.find("a", href=True)
                if not baslik_div or not a_tag:
                    continue
                baslik = baslik_div.get_text(" ", strip=True)
                link = urljoin("https://www.forummakina.com.tr", a_tag["href"])

                if link in hafiza["urls"] or benzer_haber_var_mi(baslik, hafiza) or reklam_veya_cop_mu(baslik, "", link)[0]:
                    atlanen += 1
                    continue

                date_div = item.find("div", class_="date")
                raw_liste_dt = date_div.get_text(" ", strip=True) if date_div else ""

                inner_r = requests.get(link, timeout=15, headers=HEADERS)
                inner_soup = BeautifulSoup(inner_r.content, "html.parser")
                fmt_date = gercek_tarihi_bul(raw_liste_dt, inner_soup, ".newsDetail")

                yil = yil_kontrol(fmt_date)
                if yil is None:
                    continue
                if yil < HEDEF_YIL:
                    eski_sayac += 1
                    if eski_sayac >= 3:
                        print(f"   📍 Taranan yer: {url} | Atlanan: {atlanen} | {HEDEF_YIL - 1} arşivine ulaşıldı, Eklenen: {eklenen}")
                        return
                    continue
                if yil > HEDEF_YIL:
                    continue
                eski_sayac = 0

                list_img_tag = item.find("img")
                vitrin_img = urljoin("https://www.forummakina.com.tr", list_img_tag["src"]) if (list_img_tag and list_img_tag.get("src")) else ""
                detay_img = inner_soup.find("img", src=re.compile(r"gallery/news", re.I))
                img_url = urljoin("https://www.forummakina.com.tr", detay_img["src"]) if (detay_img and detay_img.get("src")) else vitrin_img
                tam_metin = extract_clean_text(inner_r.content, ".newsDetail")

                if safe_create({
                    "haber_basligi": baslik,
                    "gorsel": img_url,
                    "Haber": tam_metin,
                    "yayin_tarihi": fmt_date,
                    "portal": "Forum Makina",
                    "url": link,
                }, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        return
            print(f"   📍 Taranan yer: {url} | Kayıt: {len(items)} | Atlanan: {atlanen} | Toplam Eklenen: {eklenen}")
        except Exception as e:
            print(f"   ⚠️ Hata (Forum Makina S.{page}): {e}")
            break
    print(f"   📊 Forum Makina bitti. Eklenen: {eklenen}")

# 2. ŞANTİYE
def scrape_santiye(hafiza):
    print(f"\n=== [2/13] Tarama: Şantiye ({HEDEF_YIL}) ===")
    eklenen = 0
    max_p = 1 if TEST_MODU else MAX_PAGES_PER_SITE
    for page in range(1, max_p + 1):
        url = f"https://www.santiye.com.tr/haberler.html?page={page}"
        try:
            r = requests.get(url, timeout=15, headers=HEADERS)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.content, "html.parser")
            items = soup.find_all("div", class_="post-content")
            if not items:
                break

            atlanen = 0
            eski_sayac = 0
            for content in items:
                date_tag = content.find("li")
                baslik_tag = content.find("h2")
                if not baslik_tag:
                    continue
                raw_dt = date_tag.get_text(" ", strip=True) if date_tag else content.get_text(" ", strip=True)
                fmt_date = format_date(raw_dt, allow_year_only_fallback=True)
                baslik = baslik_tag.get_text(strip=True)
                link = urljoin("https://www.santiye.com.tr", baslik_tag.find("a")["href"])

                if link in hafiza["urls"] or benzer_haber_var_mi(baslik, hafiza) or reklam_veya_cop_mu(baslik, "", link)[0]:
                    atlanen += 1
                    continue

                inner_r = requests.get(link, timeout=15, headers=HEADERS)
                inner_soup = BeautifulSoup(inner_r.content, "html.parser")
                if not fmt_date:
                    fmt_date = gercek_tarihi_bul(raw_dt, inner_soup, ".post-content")

                yil = yil_kontrol(fmt_date)
                if yil is None:
                    continue
                if yil < HEDEF_YIL:
                    eski_sayac += 1
                    if eski_sayac >= 3:
                        print(f"   📍 Taranan yer: {url} | Atlanan: {atlanen} | {HEDEF_YIL - 1} arşivine ulaşıldı, Eklenen: {eklenen}")
                        return
                    continue
                if yil > HEDEF_YIL:
                    continue
                eski_sayac = 0

                vitrin_img = ""
                parent_row = content.find_parent("div", class_="row")
                if parent_row:
                    gal_img = parent_row.select_one(".post-gallery img")
                    if gal_img and gal_img.get("src"):
                        vitrin_img = gal_img["src"]

                img_url = ""
                article_box = inner_soup.find("div", class_="article-post") or inner_soup.find("div", class_="block-content")
                if article_box:
                    detay_img = article_box.find("img", class_="img-responsive")
                    if detay_img and detay_img.get("src"):
                        img_url = detay_img["src"]
                if not img_url:
                    img_url = vitrin_img
                if img_url:
                    img_url = img_url.split("?")[0].strip()
                    if not img_url.startswith("http"):
                        img_url = urljoin("https://www.santiye.com.tr", img_url)

                tam_metin = extract_clean_text(inner_r.content, ".post-content", is_santiye=True)
                if safe_create({
                    "haber_basligi": baslik,
                    "gorsel": img_url,
                    "Haber": tam_metin,
                    "yayin_tarihi": fmt_date,
                    "portal": "Şantiye",
                    "url": link,
                }, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        return
            print(f"   📍 Taranan yer: {url} | Kayıt: {len(items)} | Atlanan: {atlanen} | Toplam Eklenen: {eklenen}")
        except Exception as e:
            print(f"   ⚠️ Hata (Şantiye S.{page}): {e}")
            break
    print(f"   📊 Şantiye bitti. Eklenen: {eklenen}")

# 3-4-5. FORMEN DERGİSİ
def scrape_formen(base_url, portal_name, step_label, hafiza):
    print(f"\n=== {step_label} Tarama: {portal_name} ({HEDEF_YIL}) ===")
    eklenen = 0
    max_p = 1 if TEST_MODU else MAX_PAGES_PER_SITE
    for page in range(1, max_p + 1):
        url = base_url if page == 1 else urljoin(base_url, f"page/{page}/")
        try:
            r = requests.get(url, timeout=20, headers=HEADERS)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.content, "html.parser")
            items = soup.select(".tdb_module_loop, .td_module_wrap")
            if not items:
                break

            atlanen = 0
            eski_sayac = 0
            for item in items:
                title_tag = item.find("h3", class_="entry-title")
                if not title_tag:
                    continue
                link = title_tag.find("a")["href"].strip()
                baslik = title_tag.get_text(strip=True)

                if link in hafiza["urls"] or benzer_haber_var_mi(baslik, hafiza) or reklam_veya_cop_mu(baslik, "", link)[0]:
                    atlanen += 1
                    continue

                inner_r = requests.get(link, timeout=20, headers=HEADERS)
                inner_soup = BeautifulSoup(inner_r.content, "html.parser")
                time_tag = inner_soup.find("time", class_="entry-date")
                raw_dt = (time_tag.get("datetime") or time_tag.get_text(" ", strip=True)) if time_tag else ""
                fmt_date = gercek_tarihi_bul(raw_dt, inner_soup, ".tdb_single_content")

                yil = yil_kontrol(fmt_date)
                if yil is None:
                    continue
                if yil < HEDEF_YIL:
                    eski_sayac += 1
                    if eski_sayac >= 3:
                        print(f"   📍 Taranan yer: {url} | Atlanan: {atlanen} | {HEDEF_YIL - 1} arşivine ulaşıldı, Eklenen: {eklenen}")
                        return
                    continue
                if yil > HEDEF_YIL:
                    continue
                eski_sayac = 0

                img_url = get_formen_image(item, inner_soup, base_url)
                tam_metin = extract_clean_text(inner_r.content, ".tdb_single_content")

                if safe_create({
                    "haber_basligi": baslik,
                    "gorsel": img_url,
                    "Haber": tam_metin,
                    "yayin_tarihi": fmt_date,
                    "portal": portal_name,
                    "url": link,
                }, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        return
            print(f"   📍 Taranan yer: {url} | Kayıt: {len(items)} | Atlanan: {atlanen} | Toplam Eklenen: {eklenen}")
        except Exception as e:
            print(f"   ⚠️ Hata ({portal_name} S.{page}): {e}")
            break
    print(f"   📊 {portal_name} bitti. Eklenen: {eklenen}")

# 6. MAKİNA MARKET
def scrape_makina_market(hafiza):
    print(f"\n=== [6/13] Tarama: Makina Market ({HEDEF_YIL}) ===")
    eklenen = 0
    max_p = 1 if TEST_MODU else MAX_PAGES_PER_SITE
    base_url = "https://makina-market.com.tr/category/haberler/"
    for page in range(1, max_p + 1):
        url = base_url if page == 1 else urljoin(base_url, f"page/{page}/")
        try:
            r = requests.get(url, timeout=20, headers=HEADERS)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.content, "html.parser")
            articles = soup.find_all("article")
            if not articles:
                break

            atlanen = 0
            eski_sayac = 0
            for art in articles:
                title_tag = art.find("h2", class_="cs-entry__title")
                if not title_tag:
                    continue
                link = title_tag.find("a")["href"].strip()
                baslik = title_tag.get_text(strip=True)
                dt_tag = art.find("div", class_="cs-meta-date")
                raw_dt = dt_tag.get_text(" ", strip=True) if dt_tag else ""
                fmt_date = format_date(raw_dt, allow_year_only_fallback=True)

                if link in hafiza["urls"] or benzer_haber_var_mi(baslik, hafiza) or reklam_veya_cop_mu(baslik, "", link)[0]:
                    atlanen += 1
                    continue

                inner_r = requests.get(link, timeout=20, headers=HEADERS)
                inner_soup = BeautifulSoup(inner_r.content, "html.parser")
                if not fmt_date:
                    fmt_date = gercek_tarihi_bul(raw_dt, inner_soup, ".entry-content")

                yil = yil_kontrol(fmt_date)
                if yil is None:
                    continue
                if yil < HEDEF_YIL:
                    eski_sayac += 1
                    if eski_sayac >= 3:
                        print(f"   📍 Taranan yer: {url} | Atlanan: {atlanen} | {HEDEF_YIL - 1} arşivine ulaşıldı, Eklenen: {eklenen}")
                        return
                    continue
                if yil > HEDEF_YIL:
                    continue
                eski_sayac = 0

                img_url = makina_market_detay_gorseli_bul(inner_soup, link, liste_kart=art)
                tam_metin = extract_clean_text(inner_r.content, ".entry-content")

                if safe_create({
                    "haber_basligi": baslik,
                    "gorsel": img_url,
                    "Haber": tam_metin,
                    "yayin_tarihi": fmt_date,
                    "portal": "Makina Market",
                    "url": link,
                }, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        return
            print(f"   📍 Taranan yer: {url} | Kayıt: {len(articles)} | Atlanan: {atlanen} | Toplam Eklenen: {eklenen}")
        except Exception as e:
            print(f"   ⚠️ Hata (Makina Market S.{page}): {e}")
            break
    print(f"   📊 Makina Market bitti. Eklenen: {eklenen}")

# 7. İSTİF MH
def scrape_istif_mh(hafiza):
    print(f"\n=== [7/13] Tarama: İstif MH ({HEDEF_YIL}) ===")
    eklenen = 0
    max_p = 1 if TEST_MODU else MAX_PAGES_PER_SITE
    base_url = "https://istifmaterialhandling.com/category/haber/"
    for page in range(1, max_p + 1):
        url = base_url if page == 1 else urljoin(base_url, f"page/{page}/")
        try:
            r = requests.get(url, timeout=20, headers=HEADERS)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.content, "html.parser")
            items = soup.find_all("div", class_="kanews-post-item")
            if not items:
                break

            atlanen = 0
            eski_sayac = 0
            for item in items:
                title_tag = item.find("h3", class_="kanews-post-headline")
                if not title_tag:
                    continue
                link = title_tag.find("a")["href"].strip()
                baslik = title_tag.get_text(strip=True)

                if link in hafiza["urls"] or benzer_haber_var_mi(baslik, hafiza) or reklam_veya_cop_mu(baslik, "", link)[0]:
                    atlanen += 1
                    continue

                inner_r = requests.get(link, timeout=20, headers=HEADERS)
                inner_soup = BeautifulSoup(inner_r.content, "html.parser")
                time_el = inner_soup.find("time", class_="entry-date")
                raw_dt = (time_el.get("datetime") or time_el.get_text(" ", strip=True)) if time_el else ""
                fmt_date = gercek_tarihi_bul(raw_dt, inner_soup, ".entry-content-inner")

                yil = yil_kontrol(fmt_date)
                if yil is None:
                    continue
                if yil < HEDEF_YIL:
                    eski_sayac += 1
                    if eski_sayac >= 3:
                        print(f"   📍 Taranan yer: {url} | Atlanan: {atlanen} | {HEDEF_YIL - 1} arşivine ulaşıldı, Eklenen: {eklenen}")
                        return
                    continue
                if yil > HEDEF_YIL:
                    continue
                eski_sayac = 0

                img_tag = inner_soup.select_one(".kanews-article-thumbnail img") or inner_soup.select_one(".entry-content-inner img")
                img_url = img_tag["src"] if (img_tag and img_tag.get("src") and gecerli_gorsel_mi(img_tag["src"])) else ""
                tam_metin = extract_clean_text(inner_r.content, ".entry-content-inner")

                if safe_create({
                    "haber_basligi": baslik,
                    "gorsel": img_url,
                    "Haber": tam_metin,
                    "yayin_tarihi": fmt_date,
                    "portal": "İstif MH",
                    "url": link,
                }, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        return
            print(f"   📍 Taranan yer: {url} | Kayıt: {len(items)} | Atlanan: {atlanen} | Toplam Eklenen: {eklenen}")
        except Exception as e:
            print(f"   ⚠️ Hata (İstif MH S.{page}): {e}")
            break
    print(f"   📊 İstif MH bitti. Eklenen: {eklenen}")

# 8-9. LHT & MADEN OCAK DERGİSİ
def scrape_newsplus_theme(base_url, portal_name, step_label, hafiza):
    print(f"\n=== {step_label} Tarama: {portal_name} ({HEDEF_YIL}) ===")
    eklenen = 0
    max_p = 1 if TEST_MODU else MAX_PAGES_PER_SITE
    for page in range(1, max_p + 1):
        url = base_url if page == 1 else urljoin(base_url, f"page/{page}/")
        try:
            r = requests.get(url, timeout=15, headers=HEADERS)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.content, "html.parser")
            articles = soup.find_all("article")
            if not articles:
                break

            atlanen = 0
            eski_sayac = 0
            for art in articles:
                time_tag = art.find("time")
                title_tag = art.find("h2")
                if not title_tag:
                    continue
                raw_dt = (time_tag.get("datetime") or time_tag.get_text(" ", strip=True)) if time_tag else ""
                fmt_date = format_date(raw_dt, allow_year_only_fallback=True)
                baslik = title_tag.get_text(strip=True)
                link = title_tag.find("a")["href"].strip()

                if link in hafiza["urls"] or benzer_haber_var_mi(baslik, hafiza) or reklam_veya_cop_mu(baslik, "", link)[0]:
                    atlanen += 1
                    continue

                inner_r = requests.get(link, timeout=15, headers=HEADERS)
                inner_soup = BeautifulSoup(inner_r.content, "html.parser")
                if not fmt_date:
                    fmt_date = gercek_tarihi_bul(raw_dt, inner_soup, ".entry-content.articlebody")

                yil = yil_kontrol(fmt_date)
                if yil is None:
                    continue
                if yil < HEDEF_YIL:
                    eski_sayac += 1
                    if eski_sayac >= 3:
                        print(f"   📍 Taranan yer: {url} | Atlanan: {atlanen} | {HEDEF_YIL - 1} arşivine ulaşıldı, Eklenen: {eklenen}")
                        return
                    continue
                if yil > HEDEF_YIL:
                    continue
                eski_sayac = 0

                img_tag = inner_soup.select_one(".single-post-thumb img") or inner_soup.select_one("article img")
                img_url = img_tag["src"] if (img_tag and img_tag.get("src") and gecerli_gorsel_mi(img_tag["src"])) else ""
                tam_metin = extract_clean_text(inner_r.content, ".entry-content.articlebody")

                if safe_create({
                    "haber_basligi": baslik,
                    "gorsel": img_url,
                    "Haber": tam_metin,
                    "yayin_tarihi": fmt_date,
                    "portal": portal_name,
                    "url": link,
                }, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        return
            print(f"   📍 Taranan yer: {url} | Kayıt: {len(articles)} | Atlanan: {atlanen} | Toplam Eklenen: {eklenen}")
        except Exception as e:
            print(f"   ⚠️ Hata ({portal_name} S.{page}): {e}")
            break
    print(f"   📊 {portal_name} bitti. Eklenen: {eklenen}")

# 10. KARGO HABER
def scrape_kargo_haber(hafiza):
    print(f"\n=== [10/13] Tarama: Kargo Haber ({HEDEF_YIL}) ===")
    eklenen = 0
    max_p = 1 if TEST_MODU else MAX_PAGES_PER_SITE
    base_url = "https://www.kargohaber.com"
    for page in range(1, max_p + 1):
        url = f"https://www.kargohaber.com/lojistik-haberleri-10hk-p{page}.htm"
        try:
            r = requests.get(url, timeout=20, headers=HEADERS)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.content, "html.parser")

            adaylar = []
            part1 = soup.select_one(".news_block_view .part1")
            if part1 and part1.select_one("a.content"):
                a_tag = part1.select_one("a.content")
                b_span = a_tag.find("span")
                baslik = b_span.get_text(strip=True) if b_span else a_tag.get_text(strip=True)
                dt = part1.select_one("span.date").get_text(strip=True) if part1.select_one("span.date") else ""
                adaylar.append((urljoin(base_url, a_tag["href"]), baslik, dt))

            for item in soup.select(".news_block_view .part2 .item"):
                a_tag = item.select_one("a.title")
                if a_tag:
                    dt = item.select_one("span.date").get_text(strip=True) if item.select_one("span.date") else ""
                    adaylar.append((urljoin(base_url, a_tag["href"]), a_tag.get_text(strip=True), dt))

            for item in soup.select(".news_box_view .item.item_detailed"):
                a_tag = item.select_one("a.content")
                if a_tag:
                    t_span = a_tag.select_one("span.title")
                    baslik = t_span.get_text(strip=True) if t_span else a_tag.get_text(strip=True)
                    dt = item.select_one("span.date").get_text(strip=True) if item.select_one("span.date") else ""
                    adaylar.append((urljoin(base_url, a_tag["href"]), baslik, dt))

            for li in soup.select("ul.news_list_view li"):
                a_tag = li.find("a")
                if a_tag:
                    dt = li.select_one("span.date").get_text(strip=True) if li.select_one("span.date") else ""
                    adaylar.append((urljoin(base_url, a_tag["href"]), a_tag.get_text(strip=True), dt))

            if not adaylar:
                break

            atlanen = 0
            eski_sayac = 0
            for link, baslik, dt in adaylar:
                fmt_date = format_date(dt, allow_year_only_fallback=True)
                if link in hafiza["urls"] or benzer_haber_var_mi(baslik, hafiza) or reklam_veya_cop_mu(baslik, "", link)[0]:
                    atlanen += 1
                    continue

                inner_r = requests.get(link, timeout=20, headers=HEADERS)
                inner_soup = BeautifulSoup(inner_r.content, "html.parser")
                detail_box = inner_soup.select_one(".news_detail")

                img_url = ""
                blocks = []
                if detail_box:
                    img_tag = detail_box.select_one("img.image")
                    if img_tag and img_tag.get("src"):
                        aday = urljoin(base_url, img_tag["src"].split("?")[0])
                        if gecerli_gorsel_mi(aday):
                            img_url = aday
                    date_p = detail_box.select_one("p.date")
                    if date_p:
                        fmt_date = format_date(date_p.get_text(strip=True), allow_year_only_fallback=True) or fmt_date

                    spot = detail_box.select_one("h2.short_content")
                    if spot and spot.get_text(strip=True):
                        blocks.append(spot.get_text(strip=True))
                    text_div = detail_box.select_one(".text_content")
                    if text_div:
                        blocks.extend(extract_blocks_from_container(text_div))

                if not fmt_date:
                    fmt_date = gercek_tarihi_bul(dt, inner_soup, ".news_detail")

                yil = yil_kontrol(fmt_date)
                if yil is None:
                    continue
                if yil < HEDEF_YIL:
                    eski_sayac += 1
                    if eski_sayac >= 3:
                        print(f"   📍 Taranan yer: {url} | Atlanan: {atlanen} | {HEDEF_YIL - 1} arşivine ulaşıldı, Eklenen: {eklenen}")
                        return
                    continue
                if yil > HEDEF_YIL:
                    continue
                eski_sayac = 0

                tam_metin = "\n\n".join(dict.fromkeys(blocks))
                if safe_create({
                    "haber_basligi": baslik,
                    "gorsel": img_url,
                    "Haber": tam_metin,
                    "yayin_tarihi": fmt_date,
                    "portal": "Kargo Haber",
                    "url": link,
                }, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        return
            print(f"   📍 Taranan yer: {url} | Kayıt: {len(adaylar)} | Atlanan: {atlanen} | Toplam Eklenen: {eklenen}")
        except Exception as e:
            print(f"   ⚠️ Hata (Kargo Haber S.{page}): {e}")
            break
    print(f"   📊 Kargo Haber bitti. Eklenen: {eklenen}")

# 11. THBB
def scrape_thbb(hafiza):
    print(f"\n=== [11/13] Tarama: THBB ({HEDEF_YIL}) ===")
    eklenen = 0
    max_p = 1 if TEST_MODU else MAX_PAGES_PER_SITE
    base_url = "https://www.thbb.org"
    for page in range(1, max_p + 1):
        url = f"https://www.thbb.org/haberler?page={page}"
        try:
            r = requests.get(url, timeout=20, headers=HEADERS)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.content, "html.parser")
            articles = soup.select(".entries article.entry")
            if not articles:
                break

            atlanen = 0
            eski_sayac = 0
            for art in articles:
                title_a = art.select_one("h3.entry-title a")
                if not title_a:
                    continue
                baslik = title_a.get_text(strip=True)
                link = urljoin(base_url, title_a["href"])

                time_el = art.select_one(".entry-date time")
                fmt_date = format_date(time_el.get_text(strip=True) if time_el else "", allow_year_only_fallback=True)

                yil = yil_kontrol(fmt_date)
                if yil is None:
                    continue
                if yil < HEDEF_YIL:
                    eski_sayac += 1
                    if eski_sayac >= 3:
                        print(f"   📍 Taranan yer: {url} | Atlanan: {atlanen} | {HEDEF_YIL - 1} arşivine ulaşıldı, Eklenen: {eklenen}")
                        return
                    continue
                if yil > HEDEF_YIL:
                    continue
                eski_sayac = 0

                if link in hafiza["urls"] or benzer_haber_var_mi(baslik, hafiza) or reklam_veya_cop_mu(baslik, "", link)[0]:
                    atlanen += 1
                    continue

                list_img = art.select_one("figure.entry-thumbnail img")
                vitrin_img = urljoin(base_url, list_img["src"]) if (list_img and list_img.get("src") and gecerli_gorsel_mi(list_img["src"])) else ""

                inner_r = requests.get(link, timeout=20, headers=HEADERS)
                inner_soup = BeautifulSoup(inner_r.content, "html.parser")
                single_art = inner_soup.select_one("article.entry.style-single")

                img_url = vitrin_img
                blocks = []
                if single_art:
                    hero_img = single_art.select_one("figure.entry-thumbnail img")
                    if hero_img and hero_img.get("src"):
                        aday = urljoin(base_url, hero_img["src"])
                        if gecerli_gorsel_mi(aday):
                            img_url = aday

                    content_div = single_art.select_one(".entry-content")
                    if content_div:
                        hr_tag = content_div.find("hr")
                        if hr_tag:
                            for sib in hr_tag.find_next_siblings():
                                sib.decompose()
                            hr_tag.decompose()
                        blocks.extend(extract_blocks_from_container(content_div))

                tam_metin = "\n\n".join(blocks)
                if safe_create({
                    "haber_basligi": baslik,
                    "gorsel": img_url,
                    "Haber": tam_metin,
                    "yayin_tarihi": fmt_date,
                    "portal": "THBB",
                    "url": link,
                }, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        return
            print(f"   📍 Taranan yer: {url} | Kayıt: {len(articles)} | Atlanan: {atlanen} | Toplam Eklenen: {eklenen}")
        except Exception as e:
            print(f"   ⚠️ Hata (THBB S.{page}): {e}")
            break
    print(f"   📊 THBB bitti. Eklenen: {eklenen}")

# 12. MAKİNA STORE
def scrape_makina_store(hafiza):
    print(f"\n=== [12/13] Tarama: Makina Store ({HEDEF_YIL}) ===")
    eklenen = 0
    max_p = 1 if TEST_MODU else MAX_PAGES_PER_SITE
    base_url = "https://makinastore.com"
    for page in range(1, max_p + 1):
        url = f"https://makinastore.com/haberler?page={page}"
        try:
            r = requests.get(url, timeout=20, headers=HEADERS)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.content, "html.parser")
            cards = soup.select("article.news-article-card")
            if not cards:
                break

            atlanen = 0
            eski_sayac = 0
            for card in cards:
                title_a = card.select_one('h2 a[data-ux="article-title"]')
                if not title_a:
                    continue
                baslik = title_a.get_text(strip=True)
                link = urljoin(base_url, title_a["href"])

                time_el = card.select_one("p.story-meta time")
                raw_dt = (time_el.get("datetime") or time_el.get("title") or "") if time_el else ""
                fmt_date = format_date(raw_dt, allow_year_only_fallback=True)

                if link in hafiza["urls"] or benzer_haber_var_mi(baslik, hafiza) or reklam_veya_cop_mu(baslik, "", link)[0]:
                    atlanen += 1
                    continue

                list_img = card.select_one(".news-article-thumbnail picture img")
                vitrin_img = list_img["src"] if (list_img and list_img.get("src") and gecerli_gorsel_mi(list_img["src"])) else ""

                inner_r = requests.get(link, timeout=20, headers=HEADERS)
                inner_soup = BeautifulSoup(inner_r.content, "html.parser")
                if not fmt_date:
                    fmt_date = gercek_tarihi_bul(raw_dt, inner_soup, "article.article-master")

                yil = yil_kontrol(fmt_date)
                if yil is None:
                    continue
                if yil < HEDEF_YIL:
                    eski_sayac += 1
                    if eski_sayac >= 3:
                        print(f"   📍 Taranan yer: {url} | Atlanan: {atlanen} | {HEDEF_YIL - 1} arşivine ulaşıldı, Eklenen: {eklenen}")
                        return
                    continue
                if yil > HEDEF_YIL:
                    continue
                eski_sayac = 0

                img_url = vitrin_img
                hero_img = inner_soup.select_one("figure.article-hero picture img")
                if hero_img and hero_img.get("src") and gecerli_gorsel_mi(hero_img["src"]):
                    img_url = hero_img["src"]

                blocks = []
                standfirst = inner_soup.select_one("p.article-standfirst")
                if standfirst and standfirst.get_text(strip=True):
                    blocks.append(standfirst.get_text(strip=True))

                prose_div = inner_soup.select_one("div.ty-prose")
                if prose_div:
                    blocks.extend(extract_blocks_from_container(prose_div))

                tam_metin = "\n\n".join(dict.fromkeys(blocks))
                if safe_create({
                    "haber_basligi": baslik,
                    "gorsel": img_url,
                    "Haber": tam_metin,
                    "yayin_tarihi": fmt_date,
                    "portal": "Makina Store",
                    "url": link,
                }, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        return
            print(f"   📍 Taranan yer: {url} | Kayıt: {len(cards)} | Atlanan: {atlanen} | Toplam Eklenen: {eklenen}")
        except Exception as e:
            print(f"   ⚠️ Hata (Makina Store S.{page}): {e}")
            break
    print(f"   📊 Makina Store bitti. Eklenen: {eklenen}")

# 13. MADENCİLİK TÜRKİYE
def scrape_madencilik_turkiye(hafiza):
    print(f"\n=== [13/13] Tarama: Madencilik Türkiye ({HEDEF_YIL}) ===")
    eklenen = 0
    max_p = 1 if TEST_MODU else MAX_PAGES_PER_SITE
    base_url = "https://madencilikturkiye.com/haberler/"
    for page in range(1, max_p + 1):
        url = base_url if page == 1 else urljoin(base_url, f"page/{page}/")
        try:
            r = requests.get(url, timeout=20, headers=HEADERS)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.content, "html.parser")
            modules = soup.select(".td_module_wrap")
            if not modules:
                break

            atlanen = 0
            eski_sayac = 0
            for mod in modules:
                title_a = mod.select_one("h3.entry-title a")
                if not title_a:
                    continue
                baslik = title_a.get_text(strip=True)
                link = title_a["href"].strip()

                time_el = mod.select_one("time.entry-date")
                raw_dt = (time_el.get("datetime") or time_el.get_text(" ", strip=True)) if time_el else ""
                fmt_date = format_date(raw_dt, allow_year_only_fallback=True)

                if link in hafiza["urls"] or benzer_haber_var_mi(baslik, hafiza) or reklam_veya_cop_mu(baslik, "", link)[0]:
                    atlanen += 1
                    continue

                thumb_img = mod.select_one("img.entry-thumb")
                vitrin_img = (thumb_img.get("data-img-url") or thumb_img.get("src") or "") if thumb_img else ""
                if not gecerli_gorsel_mi(vitrin_img):
                    vitrin_img = ""

                inner_r = requests.get(link, timeout=20, headers=HEADERS)
                inner_soup = BeautifulSoup(inner_r.content, "html.parser")
                if not fmt_date:
                    fmt_date = gercek_tarihi_bul(raw_dt, inner_soup, ".td-post-content")

                yil = yil_kontrol(fmt_date)
                if yil is None:
                    continue
                if yil < HEDEF_YIL:
                    eski_sayac += 1
                    if eski_sayac >= 3:
                        print(f"   📍 Taranan yer: {url} | Atlanan: {atlanen} | {HEDEF_YIL - 1} arşivine ulaşıldı, Eklenen: {eklenen}")
                        return
                    continue
                if yil > HEDEF_YIL:
                    continue
                eski_sayac = 0

                img_url = vitrin_img
                feat_a = inner_soup.select_one(".td-post-featured-image a")
                if feat_a and feat_a.get("href") and gecerli_gorsel_mi(feat_a["href"]):
                    img_url = feat_a["href"]
                else:
                    feat_img = inner_soup.select_one(".td-post-featured-image img")
                    if feat_img:
                        aday = feat_img.get("data-lazy-src") or feat_img.get("src") or ""
                        if gecerli_gorsel_mi(aday):
                            img_url = aday

                blocks = []
                content_div = inner_soup.select_one(".td-post-content")
                if content_div:
                    for junk in content_div.select(".awac-wrapper, .td-a-rec, script, style, figure"):
                        junk.decompose()
                    blocks.extend(extract_blocks_from_container(content_div))

                tam_metin = "\n\n".join(blocks)
                if safe_create({
                    "haber_basligi": baslik,
                    "gorsel": img_url,
                    "Haber": tam_metin,
                    "yayin_tarihi": fmt_date,
                    "portal": "Madencilik Türkiye",
                    "url": link,
                }, hafiza):
                    eklenen += 1
                    if TEST_MODU:
                        return
            print(f"   📍 Taranan yer: {url} | Kayıt: {len(modules)} | Atlanan: {atlanen} | Toplam Eklenen: {eklenen}")
        except Exception as e:
            print(f"   ⚠️ Hata (Madencilik Türkiye S.{page}): {e}")
            break
    print(f"   📊 Madencilik Türkiye bitti. Eklenen: {eklenen}")

if __name__ == "__main__":
    mod_adi = f"1'ER HABER DOĞRULAMA MODU ({HEDEF_YIL})" if TEST_MODU else f"GÜNLÜK & TAM ARŞİV MODU ({HEDEF_YIL})"
    print(f"🚀 MAKİNEAI İSTİHBARAT BOTU BAŞLIYOR — {mod_adi}")
    hafiza = get_existing_hafiza()
    baslangic = len(hafiza["urls"])

    guncelle_makina_market_gorselleri(hafiza)

    scrape_forum_makina(hafiza)
    scrape_santiye(hafiza)
    scrape_formen("https://formendergisi.com/haber/", "Formen - Haber", "[3/13]", hafiza)
    scrape_formen("https://formendergisi.com/roportaj/", "Formen - Röportaj", "[4/13]", hafiza)
    scrape_formen("https://formendergisi.com/dunyadan/", "Formen - Dünya", "[5/13]", hafiza)
    scrape_makina_market(hafiza)
    scrape_istif_mh(hafiza)
    scrape_newsplus_theme("https://www.lht.com.tr/kategori/haber/", "LHT", "[8/13]", hafiza)
    scrape_newsplus_theme("https://www.madenveocak.com.tr/kategori/haber/", "Maden Ocak Dergisi", "[9/13]", hafiza)
    scrape_kargo_haber(hafiza)
    scrape_thbb(hafiza)
    scrape_makina_store(hafiza)
    scrape_madencilik_turkiye(hafiza)

    toplam_yeni = len(hafiza["urls"]) - baslangic
    print(f"\n🏁 İŞLEM TAMAMLANDI! Eklenen benzersiz {HEDEF_YIL} haberi: {toplam_yeni}")
