"""Скачивает реальные флаги (flagcdn.com, Wikimedia Commons) и фото техники (Википедия).
Запускается один раз: python fetch_assets.py. Всё проходит через PIL и сохраняется в assets/."""
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

ROOT = os.path.dirname(os.path.abspath(__file__))
FLAGS = os.path.join(ROOT, "assets", "flags")
TECH = os.path.join(ROOT, "assets", "tech")
UA = {"User-Agent": "ITStepAcademyFront/1.0 (educational game)"}

HIST = {
    "ww1_DEU": ["Flag_of_the_German_Empire.svg"],
    "ww1_AUT": ["Flag_of_Austria-Hungary_(1869-1918).svg", "Flag_of_Austria-Hungary_(1869–1918).svg"],
    "ww1_TUR": ["Flag_of_the_Ottoman_Empire_(1844–1922).svg", "Flag_of_the_Ottoman_Empire.svg"],
    "ww1_ITA": ["Flag_of_Italy_(1861–1946).svg", "Flag_of_Italy_(1861-1946).svg"],
    "ww1_SRB": ["Flag_of_Serbia_(1882–1918).svg", "State_Flag_of_Serbia_(1882-1918).svg"],
    "ww1_USA": ["Flag_of_the_United_States_(1912-1959).svg", "US_flag_48_stars.svg"],
    "ww1_RAJ": ["British_Raj_Red_Ensign.svg"],
    "ww1_EGY": ["Flag_of_Egypt_(1882–1922).svg", "Flag_of_Egypt_(1882-1922).svg"],
    "ww1_BUK": ["Flag_of_the_Emirate_of_Bukhara.svg", "Flag_of_Bukhara.svg"],
    "ww1_KHI": ["Flag_of_Khiva.svg", "Flag_of_the_Khanate_of_Khiva.svg"],
    "ww1_CHN": ["Flag_of_China_(1912–1928).svg", "Flag_of_China_(1912-1928).svg"],
    "ww2_DEU": ["Flag_of_the_German_Empire.svg"],
    "ww2_ITA": ["Flag_of_Italy_(1861–1946).svg", "Flag_of_Italy_(1861-1946).svg"],
    "ww2_RUS": ["Flag_of_the_Soviet_Union.svg"],
    "ww2_CHN": ["Flag_of_the_Republic_of_China.svg"],
    "ww2_MAN": ["Flag_of_Manchukuo.svg"],
    "ww2_SRB": ["Flag_of_the_Kingdom_of_Yugoslavia.svg", "Flag_of_Yugoslavia_(1918–1941).svg"],
    "ww2_USA": ["Flag_of_the_United_States_(1912-1959).svg", "US_flag_48_stars.svg"],
    "ww2_RAJ": ["British_Raj_Red_Ensign.svg"],
    "ww2_EGY": ["Flag_of_Egypt_(1922–1958).svg", "Flag_of_Egypt_(1922-1958).svg"],
    "ww2_SVK": ["Flag_of_Slovakia_(1939–1945).svg", "Flag_of_the_First_Slovak_Republic_1939-1945.svg"],
    "ww2_MNG": ["Flag_of_the_Mongolian_People's_Republic_(1940–1945).svg",
                "Flag_of_the_Mongolian_People's_Republic_(1924–1940).svg"],
}

TECH_PAGES = {
    "inf1": "Lee–Enfield", "inf2": "Maxim_gun", "inf3": "Lewis_gun", "mot1": "Opel_Blitz",
    "inf4": "MG_42", "mech1": "Sd.Kfz._251", "inf5": "AK-47", "mech2": "BMP-1",
    "inf6": "Night-vision_device", "inf7": "Ratnik_(program)",
    "art1": "Canon_de_75_modèle_1897", "art2": "Big_Bertha_(howitzer)", "art3": "10.5_cm_leFH_18",
    "art4": "Katyusha_rocket_launcher", "art5": "M109_howitzer", "art6": "M982_Excalibur",
    "at1": "Mauser_1918_T-Gewehr", "at2": "3.7_cm_Pak_36", "at3": "7.5_cm_Pak_40",
    "at4": "9M14_Malyutka", "at5": "FGM-148_Javelin",
    "tank1": "Mark_I_tank", "tank2": "T-26", "tank3": "T-34", "tank4": "Tiger_I",
    "tank5": "T-55", "tank6": "M1_Abrams", "tank7": "T-14_Armata",
    "dd1": "Destroyer", "bb1": "HMS_Dreadnought_(1906)", "ss1": "Submarine", "nav2": "Naval_artillery",
    "cv1": "Aircraft_carrier", "nav3": "Radar", "nav4": "P-15_Termit", "nav5": "Aegis_Combat_System",
    "ind1": "Assembly_line", "res1": "Laboratory", "ind2": "Machine_tool", "dock1": "Liberty_ship",
    "ind3": "Mass_production", "res2": "ENIAC", "ind4": "Automation", "res3": "Internet",
    "ind5": "Industrial_robot", "ind6": "Smart_manufacturing",
    "doc1": "Battle_of_the_Somme", "doc2": "Stormtrooper_(Imperial_Germany)", "doc3": "Blitzkrieg",
    "doc4": "Operation_Bagration", "doc5": "Combined_arms", "doc6": "Unmanned_aerial_vehicle",
}


def get(url, timeout=20, limit=8_000_000):
    for attempt in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return r.read(limit)
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 4:
                raise
            time.sleep(3 * (attempt + 1))


def save_img(data, path, size=None, cover=None):
    im = Image.open(io.BytesIO(data))
    im.load()
    rgba = im.convert("RGBA")
    im = Image.new("RGB", rgba.size, (255, 255, 255))
    im.paste(rgba, mask=rgba.split()[3])
    if cover:
        w, h = cover
        k = max(w / im.width, h / im.height)
        im = im.resize((max(w, round(im.width * k)), max(h, round(im.height * k))), Image.LANCZOS)
        x, y = (im.width - w) // 2, (im.height - h) // 2
        im = im.crop((x, y, x + w, y + h))
    elif size:
        im = im.resize(size, Image.LANCZOS)
    im.save(path, quality=88)


def flag_modern(item):
    tag, iso = item
    path = os.path.join(FLAGS, tag + ".png")
    if os.path.exists(path):
        return tag, True
    try:
        save_img(get(f"https://flagcdn.com/w160/{iso}.png"), path, size=(96, 64))
        return tag, True
    except Exception as e:
        return tag, repr(e)


def flag_hist(item):
    key, files = item
    path = os.path.join(FLAGS, key + ".png")
    if os.path.exists(path):
        return key, True
    err = None
    for f in files:
        try:
            url = "https://commons.wikimedia.org/wiki/Special:FilePath/" + urllib.parse.quote(f) + "?width=160"
            save_img(get(url), path, size=(96, 64))
            return key, True
        except Exception as e:
            err = repr(e)
    return key, err


def tech_pic(item):
    tid, page = item
    path = os.path.join(TECH, tid + ".jpg")
    if os.path.exists(path):
        return tid, True
    try:
        meta = json.loads(get("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(page)))
        src = (meta.get("thumbnail") or meta.get("originalimage") or {}).get("source")
        if not src:
            return tid, "нет картинки"
        src = src.replace("/320px-", "/640px-") if "/320px-" in src else src
        save_img(get(src), path, cover=(320, 200))
        return tid, True
    except Exception as e:
        return tid, repr(e)


def main():
    os.makedirs(FLAGS, exist_ok=True)
    os.makedirs(TECH, exist_ok=True)
    with open(os.path.join(ROOT, "data", "ne_50m_admin_0_countries.geojson"), encoding="utf-8") as f:
        props = [ft["properties"] for ft in json.load(f)["features"]]
    iso = {}
    for p in props:
        code = str(p.get("ISO_A2_EH") or p.get("ISO_A2") or "")
        if len(code) == 2 and code.isalpha():
            iso[p["ADM0_A3"]] = code.lower()
    iso.setdefault("KOS", "xk")
    iso.setdefault("SAH", "eh")
    fails = []
    with ThreadPoolExecutor(8) as ex:
        for name, ok in list(ex.map(flag_modern, iso.items())) + list(ex.map(flag_hist, HIST.items())) \
                + list(ex.map(tech_pic, TECH_PAGES.items())):
            if ok is not True:
                fails.append((name, ok))
    print("flags:", len(os.listdir(FLAGS)), "tech:", len(os.listdir(TECH)))
    for f in fails:
        print("FAIL", *f)
    return 0




LEADERS = os.path.join(ROOT, "assets", "leaders")
HIST_LEADERS = {
    "ww1": {
        "DEU": "Wilhelm_II", "AUT": "Franz_Joseph_I_of_Austria", "TUR": "Mehmed_V", "FRA": "Raymond_Poincaré",
        "GBR": "George_V", "RUS": "Nicholas_II", "ITA": "Victor_Emmanuel_III", "USA": "Woodrow_Wilson",
        "JPN": "Emperor_Taishō", "SRB": "Peter_I_of_Serbia", "BGR": "Ferdinand_I_of_Bulgaria",
        "ROU": "Carol_I_of_Romania", "BEL": "Albert_I_of_Belgium", "GRC": "Constantine_I_of_Greece",
        "CHN": "Yuan_Shikai", "ESP": "Alfonso_XIII", "NLD": "Wilhelmina_of_the_Netherlands", "SWE": "Gustaf_V",
        "NOR": "Haakon_VII", "DNK": "Christian_X", "PRT": "Manuel_de_Arriaga", "MNE": "Nicholas_I_of_Montenegro",
        "BRA": "Hermes_da_Fonseca", "MEX": "Victoriano_Huerta", "IRN": "Ahmad_Shah_Qajar", "THA": "Vajiravudh",
        "ETH": "Lij_Iyasu", "CAN": "Robert_Borden", "AUS": "Joseph_Cook", "EGY": "Abbas_II_of_Egypt",
        "RAJ": "Charles_Hardinge,_1st_Baron_Hardinge_of_Penshurst", "BUK": "Mohammed_Alim_Khan",
        "FIN": "Nicholas_II", "ARG": "Victorino_de_la_Plaza", "NZL": "William_Massey",
        "ZAF": "Louis_Botha", "AFG": "Habibullah_Khan",
    },
    "ww2": {
        "DEU": "Adolf_Hitler", "ITA": "Benito_Mussolini", "JPN": "Hirohito", "GBR": "Neville_Chamberlain",
        "FRA": "Édouard_Daladier", "RUS": "Joseph_Stalin", "USA": "Franklin_D._Roosevelt", "CHN": "Chiang_Kai-shek",
        "POL": "Ignacy_Mościcki", "SRB": "Prince_Paul_of_Yugoslavia", "HUN": "Miklós_Horthy",
        "ROU": "Carol_II_of_Romania", "BGR": "Boris_III_of_Bulgaria", "FIN": "Kyösti_Kallio", "TUR": "İsmet_İnönü",
        "ESP": "Francisco_Franco", "PRT": "António_de_Oliveira_Salazar", "SWE": "Per_Albin_Hansson",
        "NOR": "Haakon_VII", "NLD": "Wilhelmina_of_the_Netherlands", "BEL": "Leopold_III_of_Belgium",
        "GRC": "Ioannis_Metaxas", "CAN": "William_Lyon_Mackenzie_King", "AUS": "Robert_Menzies",
        "NZL": "Michael_Joseph_Savage", "ZAF": "Jan_Smuts", "BRA": "Getúlio_Vargas", "MEX": "Lázaro_Cárdenas",
        "ARG": "Roberto_Marcelino_Ortiz", "MAN": "Puyi", "SVK": "Jozef_Tiso", "MNG": "Khorloogiin_Choibalsan",
        "PHL": "Manuel_L._Quezon", "RAJ": "Victor_Hope,_2nd_Marquess_of_Linlithgow", "EGY": "Farouk_of_Egypt",
        "IRN": "Reza_Shah", "THA": "Plaek_Phibunsongkhram", "EST": "Konstantin_Päts", "LVA": "Kārlis_Ulmanis",
        "LTU": "Antanas_Smetona", "IRL": "Éamon_de_Valera", "DNK": "Christian_X", "SAU": "Ibn_Saud",
        "AFG": "Mohammed_Zahir_Shah", "IRQ": "Faisal_II_of_Iraq", "CHE": "Philipp_Etter",
    },
}
PM_RULES = {"GBR", "DEU", "JPN", "ITA", "ESP", "CAN", "AUS", "NZL", "IND", "NLD", "BEL", "SWE", "NOR", "DNK",
            "ISR", "PAK", "BGD", "IRQ", "GRC", "HUN", "CZE", "SVK", "AUT", "PRT", "IRL", "FIN", "EST", "LVA",
            "LTU", "POL", "BGR", "HRV", "SVN", "ALB", "MNE", "MKD", "SRB", "ARM", "GEO", "THA", "MYS", "NPL",
            "LKA", "MLT", "LUX", "ISL", "KHM", "JAM", "SGP", "MDA", "TTO", "BHS"}

SPARQL = """SELECT ?iso ?p ?who ?whoLabel ?img WHERE {
  VALUES ?p { "P35" "P6" }
  ?c wdt:P297 ?iso . ?c ?pd ?st . ?st ?ps ?who .
  BIND(IRI(CONCAT(STR(p:), ?p)) AS ?pd) BIND(IRI(CONCAT(STR(ps:), ?p)) AS ?ps)
  FILTER NOT EXISTS { ?st pq:P582 ?end }
  FILTER NOT EXISTS { ?c wdt:P576 ?gone }
  ?who wdt:P18 ?img .
  SERVICE wikibase:label { bd:serviceParam wikibase:language "ru,en". }
}"""


def portrait(data, path):
    im = Image.open(io.BytesIO(data))
    im.load()
    im = im.convert("RGB")
    w, h = im.size
    tw = min(w, int(h * 0.75))
    th = int(tw / 0.75)
    x = (w - tw) // 2
    y = int((h - th) * 0.15) if h > th else 0
    im = im.crop((x, y, x + tw, y + min(th, h))).resize((150, 200), Image.LANCZOS)
    im.save(path, quality=88)


def leaders():
    os.makedirs(LEADERS, exist_ok=True)
    names_path = os.path.join(LEADERS, "names.json")
    names = json.load(open(names_path, encoding="utf-8")) if os.path.exists(names_path) else {}
    fails = []
    qids = {}
    for mode, table in HIST_LEADERS.items():
        for tag, page in table.items():
            key = f"{mode}_{tag}"
            path = os.path.join(LEADERS, key + ".jpg")
            try:
                meta = json.loads(get("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(page)))
                qids[key] = meta.get("wikibase_item")
                names.setdefault(key, meta.get("title", page.replace("_", " ")))
                if not os.path.exists(path):
                    src = (meta.get("thumbnail") or {}).get("source")
                    portrait(get(src), path)
                time.sleep(0.2)
            except Exception as e:
                fails.append((key, repr(e)))
    ids = sorted({q for q in qids.values() if q})
    ru = {}
    for i in range(0, len(ids), 45):
        url = ("https://www.wikidata.org/w/api.php?action=wbgetentities&format=json&props=labels&languages=ru|en&ids="
               + "|".join(ids[i:i + 45]))
        for q, ent in json.loads(get(url)).get("entities", {}).items():
            lab = ent.get("labels", {})
            ru[q] = (lab.get("ru") or lab.get("en") or {}).get("value")
    for key, q in qids.items():
        if ru.get(q):
            names[key] = ru[q]
    with open(os.path.join(ROOT, "data", "ne_50m_admin_0_countries.geojson"), encoding="utf-8") as f:
        props = [ft["properties"] for ft in json.load(f)["features"]]
    iso2tag = {}
    for p in props:
        code = str(p.get("ISO_A2_EH") or "")
        if len(code) == 2 and code.isalpha():
            iso2tag.setdefault(code.upper(), p["ADM0_A3"])
    rows = json.loads(get("https://query.wikidata.org/sparql?format=json&query=" + urllib.parse.quote(SPARQL),
                          timeout=90))["results"]["bindings"]
    best = {}
    for r in rows:
        tag = iso2tag.get(r["iso"]["value"])
        if not tag:
            continue
        prop = r["p"]["value"]
        want = "P6" if tag in PM_RULES else "P35"
        rank = 0 if prop == want else 1
        if tag not in best or rank < best[tag][0]:
            best[tag] = (rank, r["whoLabel"]["value"], r["img"]["value"])
    for tag, (_, name, img) in sorted(best.items()):
        key = f"modern_{tag}"
        path = os.path.join(LEADERS, key + ".jpg")
        names[key] = name
        if os.path.exists(path):
            continue
        try:
            portrait(get(img.replace("http://", "https://") + "?width=300"), path)
            time.sleep(0.25)
        except Exception as e:
            fails.append((key, repr(e)))
    with open(names_path, "w", encoding="utf-8") as f:
        json.dump(names, f, ensure_ascii=False, indent=0)
    print("leaders:", len([n for n in os.listdir(LEADERS) if n.endswith(".jpg")]))
    for f in fails:
        print("FAIL", *f)


SR_URL = "https://naciscdn.org/naturalearth/50m/raster/SR_50M.zip"
OB_URL = "https://naciscdn.org/naturalearth/50m/raster/OB_50M.zip"


def relief():
    """Теневой рельеф суши и морского дна Natural Earth → data/relief.npz в проекции карты игры."""
    import numpy as np
    from settings import DATA
    land, sea = _reproject(SR_URL), _reproject(OB_URL)
    np.savez_compressed(os.path.join(DATA, "relief.npz"), relief=land, sea=sea)
    print("рельеф готов:", land.shape, sea.shape)


def _reproject(url):
    import json
    import zipfile

    import numpy as np
    from scipy import ndimage

    import mapgen
    from settings import MAP_META
    data = get(url, timeout=300, limit=80_000_000)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        name = next(n for n in z.namelist() if n.lower().endswith((".tif", ".tiff")))
        Image.MAX_IMAGE_PIXELS = 80_000_000
        img = Image.open(io.BytesIO(z.read(name))).convert("L")
    img = img.resize((6000, 3000), Image.LANCZOS)
    sr = np.asarray(img, dtype=np.float32)
    meta = json.load(open(MAP_META, encoding="utf-8"))
    w, h = meta["w"], meta["h"]
    xs, ys = np.meshgrid(np.arange(w) + 0.5, np.arange(h) + 0.5, indexing="ij")
    lon, lat = mapgen.unproject(xs, ys)
    px = (lon + 180) / 360 * sr.shape[1] - 0.5
    py = (90 - lat) / 180 * sr.shape[0] - 0.5
    out = ndimage.map_coordinates(sr, [py, px], order=1, mode="nearest")
    return np.clip(out, 0, 255).astype(np.uint8)


if __name__ == "__main__":
    if "relief" in sys.argv:
        sys.exit(relief())
    sys.exit(leaders() if "leaders" in sys.argv else main())
