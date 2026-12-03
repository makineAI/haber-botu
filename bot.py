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

BASEROW_TOKEN = os.environ.get("BASEROW_TOKEN")
BASEROW_TABLE_ID = "1197624"
HEDEF_YIL = datetime.now().year
TEST_MODU = True
MAX_PAGES_PER_SITE = 45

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

def format_date(date_str):
    if not date_str:
        return None
    date_str = re.sub(r"\s+", " ", str(date_str)).strip()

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
    if not month:
        return None

    without_year = re.sub(rf"\b{year}\b", " ", low)
    day_match = re.search(r"\b(0?[1-9]|[12]\d|3[01])\b", without_year)
    if not day_match:
        return None
    day = day_match.group(1).zfill(2)
    return f"{year}-{month}-{day}"

def gercek_tarihi_bul(raw_candidate="", soup=None, container_selector=None):
    parsed = format_date(raw_candidate)
    if parsed:
        return parsed
    if not soup:
        return None

    for prop in ["article:published_time", "og:published_time", "pubdate", "date"]:
        meta = soup.find("meta", property=prop) or soup.find("meta", attrs={"name": prop})
        if meta and meta.get("content"):
            parsed = format_date(meta["content"])
            if parsed:
                return parsed

    for t in soup.find_all("time"):
        for cand in [t.get_text(" ", strip=True), t.get("datetime", ""), t.get("title", "")]:
            parsed = format_date(cand)
            if parsed:
                return parsed

    for el in soup.select(".date, .tarih, .post-date, .entry-date, .news-date, .cs-meta-date, .td-post-date, .info, .meta"):
        parsed = format_date(el.get_text(" ", strip=True))
        if parsed:
            return parsed

    target = soup.select_one(container_selector) if container_selector else soup
    if target:
        parsed = format_date(target.get_text(" ", strip=True)[:700])
        if parsed:
            return parsed

    return None

def yil_kontrol(formatted_date):
    if not formatted_date:
        return None
    try:
        return int(formatted_date[:4])
    except Exception:
        return None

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

def get_existing_hafiza():
    hafiza = {"urls": set(), "titles": []}
    next_url = f"https://api.baserow.io/api/database/rows/table/{BASEROW_TABLE_ID}/?user_field_names=true&size=200"
    headers = {"Authorization": f"Token {BASEROW_TOKEN}"}
    try:
        while next_url:
            res = requests.get(next_url, headers=headers, timeout=20)
            if res.status_code == 200:
                data = res.json()
                for row in data.get("results", []):
                    if row.get("url"):
                        hafiza["urls"].add(row["url"].strip())
                    if row.get("haber_basligi"):
                        hafiza["titles"].append((normalize_title(row["haber_basligi"]), tokenize(row["haber_basligi"])))
                next_url = data.get("next")
            else:
                break
        print(f"📋 Baserow'dan {len(hafiza['urls'])} URL ve {len(hafiza['titles'])} başlık yüklendi.")
    except Exception as e:
        print(f"⚠️ Baserow hafıza hatası: {e}")
    return hafiza

def upload_image_to_baserow(img_url):
    if not img_url:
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
        print(f"   ⏭️ Tarih {HEDEF_YIL} değil ({yayin_tarihi}), atlandı: {baslik[:40]}...")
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
        print(f"   ✅ [Tarih: {yayin_tarihi}] {baslik[:52]}...")
        time.sleep(0.4)
        return True
    else:
        print(f"   ❌ Kayıt Hatası ({res.status_code}): {res.text}")
    return False

# FORUM MAKİNA — TEŞHİS & DOĞRULAMA
def scrape_forum_makina(hafiza):
    print(f"\n=== [1/13] Tarama: Forum Makina ({HEDEF_YIL}) ===")
    try:
        r = requests.get("https://www.forummakina.com.tr/tr/haberler?page=1", timeout=15, headers=HEADERS)
        print(f"   🌐 HTTP Durum: {r.status_code}")
        soup = BeautifulSoup(r.content, "html.parser")
        items = soup.find_all("li", class_="news")
        print(f"   📦 Sayfa 1'de bulunan 'li.news' sayısı: {len(items)}")

        for idx, item in enumerate(items[:6]):
            baslik_div = item.find("div", class_="title")
            a_tag = item.find("a", href=True)
            if not baslik_div or not a_tag:
                continue
            baslik = baslik_div.get_text(" ", strip=True)
            link = urljoin("https://www.forummakina.com.tr", a_tag["href"])
            date_div = item.find("div", class_="date")
            raw_liste_dt = date_div.get_text(" ", strip=True) if date_div else ""

            inner_r = requests.get(link, timeout=15, headers=HEADERS)
            inner_soup = BeautifulSoup(inner_r.content, "html.parser")
            fmt_date = gercek_tarihi_bul(raw_liste_dt, inner_soup, ".newsDetail")

            list_img_tag = item.find("img")
            vitrin_img = urljoin("https://www.forummakina.com.tr", list_img_tag["src"]) if (list_img_tag and list_img_tag.get("src")) else ""
            detay_img = inner_soup.find("img", src=re.compile(r"gallery/news", re.I))
            img_url = urljoin("https://www.forummakina.com.tr", detay_img["src"]) if (detay_img and detay_img.get("src")) else vitrin_img
            tam_metin = extract_clean_text(inner_r.content, ".newsDetail")

            print(f"   🔍 #{idx+1} | ListeDt: '{raw_liste_dt}' -> Çözülen: '{fmt_date}' | Metin: {len(tam_metin)} krk | {baslik[:40]}")

            if fmt_date and yil_kontrol(fmt_date) == HEDEF_YIL:
                if safe_create({
                    "haber_basligi": baslik,
                    "gorsel": img_url,
                    "Haber": tam_metin,
                    "yayin_tarihi": fmt_date,
                    "portal": "Forum Makina",
                    "url": link,
                }, hafiza):
                    if TEST_MODU:
                        return
    except Exception as e:
        print(f"   ❌ Hata (Forum Makina): {e}")

if __name__ == "__main__":
    print(f"🔎 FORUMLU TEŞHİS ÇALIŞIYOR ({HEDEF_YIL})...")
    hafiza = get_existing_hafiza()
    scrape_forum_makina(hafiza)
