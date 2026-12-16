"""Seed the site with twelve readable demo stories.

These stories are condensed from the user's earlier HTML archive
(`Verkkosivu/output`) so that the fresh site is not empty before the first
real GitHub Actions run. They are *not* a live run and contain no fabricated
search results. Run the normal pipeline to replace/extend them with real data.
"""

from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.processor import NewsProcessor, _write_json  # noqa: E402
from pipeline.settings import Settings  # noqa: E402


def wiki(title: str, lang: str = "fi") -> dict[str, str]:
    slug = quote(title.replace(" ", "_"), safe="()_,-")
    return {"title": title, "url": f"https://{lang}.wikipedia.org/wiki/{slug}"}


def story(
    *,
    id: str,
    title: str,
    summary: str,
    date: str,
    time: str,
    category: str,
    url: str,
    original_title: str,
    opinion: tuple[str, str],
    claims: list[str],
    queries: list[str],
    wikipedia: list[dict[str, str]] | None = None,
) -> dict:
    created_at = f"{date}T20:15:00Z"
    return {
        "schema_version": 1,
        "id": id,
        "title": title,
        "summary": summary,
        "created_at": created_at,
        "date": date,
        "time": time,
        "published_at": f"{date}T{time}:00",
        "category": category,
        "source_names": [category],
        "source_count": 1,
        "source_files": [],
        "sources": [
            {
                "source": category,
                "original_title": original_title,
                "url": url,
                "date": date,
                "time": time,
                "text": "",
                "file": "",
            }
        ],
        "analysis": {
            "opinion": {
                "label": opinion[0],
                "explanation": opinion[1],
                "raw": None,
            },
            "wikipedia": wikipedia or [],
            "fact_check": {
                "claims": claims,
                "queries": queries,
                "results": [],
                "comparison": "Vertailua ei voitu tehdä (ei vaihtoehtoisia lähteitä).",
            },
        },
    }


STORIES = [
    story(
        id="2026-07-22-helsingin-poliisi-vastasi-aiempaa-useampiin-tehtaviin",
        title="Helsingin poliisi vastasi aiempaa useampiin tehtäviin alkuvuonna",
        summary=(
            "Helsingin poliisin hälytystehtäviä oli tammi–kesäkuussa noin 81 000, "
            "mikä on 5,2 prosenttia enemmän kuin edellisvuonna. Poliisin mukaan "
            "tutkinta-aikoja on lyhennetty ja yli 55 prosenttia rikoslakirikoksista "
            "on selvitetty. Valvontaa on lisätty alueilla, joilla häiriöitä ja "
            "rikollisuutta on eniten."
        ),
        date="2026-07-22",
        time="22:29",
        category="Kotimaa",
        url="https://high.fi/rd.cfm?rid=978&sid=3226650943&src=rss",
        original_title="Helsingin rikollisuus kasvaa, poliisi on toiminut tehokkaammin",
        opinion=(
            "ANALYYSI",
            "Juttu yhdistää poliisin tilastolukuja ja tulkintaa siitä, että poliisi "
            "on toiminut aiempaa tehokkaammin. Sävy on asiallinen, mutta "
            "tehokkuusväite on toimituksellinen päätelmä.",
        ),
        claims=[
            "Helsingin poliisin hälytystehtäviä oli tammi–kesäkuussa noin 81 000.",
            "Hälytystehtävien määrä kasvoi 5,2 prosenttia edellisvuodesta.",
            "Yli 55 prosenttia rikoslakirikoksista on selvitetty.",
        ],
        queries=[
            "Helsingin poliisi hälytystehtävät 2026",
            "Helsingin poliisi selvitysprosentti 2026",
        ],
        wikipedia=[wiki("Helsingin poliisilaitos")],
    ),
    story(
        id="2026-07-22-harjulinjan-sahkolinjaa-perustellaan-teollisuuden-tarpeella",
        title="Harjulinjan sähkölinjaa perustellaan teollisuuden ja datakeskusten tarpeella",
        summary=(
            "Suunnitteilla oleva Harjulinja kulkisi Kymenlaaksosta pohjoiseen ja "
            "välittäisi sähköä muun muassa datakeskuksille ja teollisuudelle. Hanketta "
            "vastustava yhdistys pelkää, että linja raivaisi metsää ja muuttaisi "
            "maaseudun maisemaa liikaa, ja toivoo asiasta kunnallisia kansanäänestyksiä. "
            "Suunnittelun kerrotaan herättäneen runsaasti vastustusta."
        ),
        date="2026-07-22",
        time="22:23",
        category="Keski-Suomi",
        url="https://high.fi/rd.cfm?rid=1173&sid=3226717778&src=rss",
        original_title=(
            "Harjulinjaa, joka halkoisi Suomen Kymenlaaksosta pohjoiseen, tulee "
            "tyydyttää datakeskusten ja teollisuuden sähköntarve."
        ),
        opinion=(
            "ANALYYSI",
            "Juttu taustoittaa sähkölinjahanketta ja asettaa vastustajien pelot "
            "rakentamistarpeen rinnalle. Kokonaisuus on neutraali, mutta "
            "taustoittava ote tekee siitä analyysin.",
        ),
        claims=[
            "Harjulinja kulkisi Kymenlaaksosta pohjoiseen.",
            "Hankkeen on tarkoitus välittää sähköä datakeskuksille ja teollisuudelle.",
            "Linjaa vastustava yhdistys haluaa kunnallisia kansanäänestyksiä.",
        ],
        queries=[
            "Harjulinja sähkölinja Kymenlaakso",
            "Harjulinja kansanäänestys datakeskukset",
        ],
    ),
    story(
        id="2026-07-22-poliisi-takavarikoi-mikkelissa-15-kiloa-epailtya-amfetamiinia",
        title="Poliisi takavarikoi Mikkelissä 1,5 kiloa epäiltyä amfetamiinia",
        summary=(
            "Etelä-Suomen poliisi on takavarikoinut Mikkelissä 1,5 kilogrammaa "
            "epäiltyä amfetamiinia. Määrä vastaa noin 15 000 käyttöannosta. Tapausta "
            "tutkitaan törkeänä huumausainerikoksena, ja sama henkilö on vangittu "
            "myös ampumistapauksen vuoksi."
        ),
        date="2026-07-22",
        time="22:22",
        category="Etelä-Savo",
        url="https://high.fi/rd.cfm?rid=1210&sid=3226602062&src=rss",
        original_title=(
            "Etelä-Suomen poliisi teki Mikkelissä merkittävän huumetakavarikon"
        ),
        opinion=(
            "UUTINEN",
            "Juttu esittää poliisin tiedot takavarikon määrästä, rikosnimikkeestä "
            "ja tutkinnan etenemisestä ilman arvioivia ilmauksia.",
        ),
        claims=[
            "Mikkelistä takavarikoitiin 1,5 kilogrammaa epäiltyä amfetamiinia.",
            "Takavarikon määrä vastaa noin 15 000 käyttöannosta.",
            "Tapausta tutkitaan törkeänä huumausainerikoksena.",
        ],
        queries=[
            "Mikkeli amfetamiini takavarikko heinäkuu 2026",
            "Etelä-Suomen poliisi Mikkeli huumetakavarikko",
        ],
        wikipedia=[wiki("Mikkeli")],
    ),
    story(
        id="2026-07-17-alinopeus-on-kirjoittajan-mukaan-vaarallisempaa-kuin-ylinopeus",
        title="Alinopeus on vaarallisempaa kuin ylinopeus",
        summary=(
            "Mielipidekirjoitus ottaa kantaa liikennekeskusteluun ja väittää, että "
            "alinopeus on vaarallisempaa kuin ylinopeus. Kirjoittaja viittaa "
            "poliisitarkastaja Heikki Ihalaisen arvioon ja perää puuttumista "
            "alinopeuteen liikenteessä."
        ),
        date="2026-07-17",
        time="01:47",
        category="Keski-Suomi",
        url="https://high.fi/rd.cfm?rid=1173&sid=3224511500&src=rss",
        original_title=(
            "Alinopeus on vaarallisempaa kuin ylinopeus. Ylinopeus aiheuttaa paljon "
            "paljon liikennevahinkoa, kun taas alinopeus aiheuttaa harvaa "
            "liikennevahinkoa."
        ),
        opinion=(
            "MIELIPIDE",
            "Teksti on selvästi kannanotto, joka rakentuu kirjoittajan omalle "
            "väitteelle alinopeuden vaarallisuudesta. Se ei ole neutraali "
            "uutisraportti.",
        ),
        claims=[
            "Kirjoituksen mukaan alinopeus on vaarallisempaa kuin ylinopeus.",
            "Kirjoittaja vetoaa poliisitarkastaja Heikki Ihalaisen arvioon.",
        ],
        queries=[
            "Heikki Ihalainen alinopeus ylinopeus",
            "alinopeuden vaarallisuus liikenteessä",
        ],
    ),
    story(
        id="2026-07-14-aleksanteri-kivimaki-pysyy-etsintakuulutettuna",
        title="Aleksanteri Kivimäki pysyy etsintäkuulutettuna, vaikka ottaisi yhteyttä viranomaisiin",
        summary=(
            "Rikosseuraamuslaitoksen mukaan Aleksanteri Kivimäki pysyy "
            "etsintäkuulutettuna, vaikka hän ottaisi yhteyttä viranomaisiin. "
            "Etsintäkuulutus puretaan vasta, kun hänet tavoitetaan fyysisesti tai "
            "hän saapuu vankilaan. Rikosseuraamuslaitoksella on tällä hetkellä noin "
            "60 kansainvälistä etsintäkuulutusta."
        ),
        date="2026-07-14",
        time="11:10",
        category="Kotimaa",
        url="https://high.fi/rd.cfm?rid=1008&sid=3223705860&src=rss",
        original_title=(
            "Aleksanteri Kivimäki pysyy etsintäkuulutettuna, vaikka hän ottaisi "
            "yhteyttä viranomaisiin."
        ),
        opinion=(
            "UUTINEN",
            "Juttu siteeraa Rikosseuraamuslaitoksen virkamiehen selvitystä "
            "etsintäkuulutuksen ehdoista ja esittää asian ilman omaa kannanottoa.",
        ),
        claims=[
            "Kivimäki pysyy etsintäkuulutettuna, vaikka ottaisi yhteyttä viranomaisiin.",
            "Etsintäkuulutus puretaan vasta, kun hänet tavoitetaan fyysisesti tai hän saapuu vankilaan.",
            "Rikosseuraamuslaitoksella on noin 60 kansainvälistä etsintäkuulutusta.",
        ],
        queries=[
            "Aleksanteri Kivimäki etsintäkuulutus",
            "Rikosseuraamuslaitos kansainväliset etsintäkuulutukset",
        ],
        wikipedia=[
            wiki("Aleksanteri Kivimäki", lang="en"),
            wiki("Vastaamo data breach", lang="en"),
        ],
    ),
    story(
        id="2026-07-14-ahomansikoita-kasvaa-enemman-kuin-vuosikymmeniin",
        title="Ahomansikoita kasvaa enemmän kuin vuosikymmeniin",
        summary=(
            "Tänä kesänä ahomansikoita kasvaa enemmän kuin vuosikymmeniin. "
            "Kasvitutkijan pihassa satoa on riittänyt jopa jääkaappiin asti. "
            "Pohjoisimmat kasvupaikat sijaitsevat Keski-Lapissa, joten satokausi "
            "jatkuu Suomessa vielä pitkään. Lajin määrä on kuitenkin ollut "
            "vähenemään päin jo pitkään."
        ),
        date="2026-07-14",
        time="10:10",
        category="Kotimaa",
        url="https://high.fi/rd.cfm?rid=1008&sid=3223690045&src=rss",
        original_title="Ahomansikoita kasvaa enemmän kuin vuosikymmeniin",
        opinion=(
            "UUTINEN",
            "Juttu kertoo ajankohtaisesta marjasatotilanteesta ja nojaa "
            "asiantuntijan havaintoihin. Se ei esitä kirjoittajan omaa kantaa.",
        ),
        claims=[
            "Ahomansikoita kasvaa tänä kesänä enemmän kuin vuosikymmeniin.",
            "Pohjoisimmat ahomansikat kasvavat Keski-Lapissa.",
            "Ahomansikoiden määrä on vähentynyt pitkällä aikavälillä.",
        ],
        queries=["ahomansikka sato 2026", "ahomansikka elinympäristö väheneminen"],
        wikipedia=[wiki("Ahomansikka")],
    ),
    story(
        id="2026-07-14-saynatsalon-kinkosalmen-sillan-korjaus-alkaa-heinakuussa",
        title="Säynätsalon Kinkosalmen sillan korjaus alkaa heinäkuussa",
        summary=(
            "Säynätsalon Kinkosalmen sillan korjaus alkaa heinäkuussa. Työmaan "
            "valmistelutyöt käynnistyvät keskiviikkona 15.7., ja muuttuneet "
            "liikennejärjestelyt tulevat voimaan maanantaista 20.7. alkaen "
            "Kinkovuorentiellä. Sillalta korjataan betonirakenteita ja kannen "
            "vesieristeitä sekä uusitaan kaiteita. Jyväskylän kaupungin tilaaman "
            "urakan toteuttaa Oteran Oy."
        ),
        date="2026-07-14",
        time="10:07",
        category="Keski-Suomi",
        url="https://high.fi/rd.cfm?rid=1787&sid=3223689933&src=rss",
        original_title=(
            "Säynätsalon Kinkosalmen sillan korjaus alkaa 20.7. ja vaikuttaa sillan "
            "liikennejärjestelyihin (Jyväskylän kaupunki)"
        ),
        opinion=(
            "UUTINEN",
            "Juttu välittää viranomaisen tiedot korjausaikataulusta ja "
            "liikennejärjestelyistä suoraan ilman toimituksellista tulkintaa.",
        ),
        claims=[
            "Sillan korjauksen valmistelutyöt alkavat 15.7.",
            "Muuttuneet liikennejärjestelyt tulevat voimaan 20.7.",
            "Urakan toteuttaa Oteran Oy.",
        ],
        queries=[
            "Kinkosalmen silta korjaus 2026",
            "Säynätsalo Kinkovuorentie liikennejärjestelyt",
        ],
        wikipedia=[wiki("Säynätsalo")],
    ),
    story(
        id="2026-07-14-vr-myy-yksityisille-toimijoille-ison-eran-kalustoa",
        title="VR myy yksityisille raideliikenteen toimijoille ison erän kalustoa syksyllä",
        summary=(
            "VR myy syksyllä 33 dieselveturia, 8 sähköveturia ja 41 tavaravaunua. "
            "Ostajaehdokkaita on ilmoittautunut kymmenkunta, ja monet heistä ovat "
            "logistiikka-alan yrityksiä. VR on myynyt kalustoa kolmen vuoden ajan, "
            "ja edellinen huutokauppa järjestettiin viime syksynä. Yhtiö on hankkinut "
            "tilalle 60 uudempaa veturia."
        ),
        date="2026-07-14",
        time="08:07",
        category="Etelä-Savo",
        url="https://high.fi/rd.cfm?rid=1210&sid=3223654976&src=rss",
        original_title=(
            "VR myy yksityisille raideliikenteen toimijoille ison erän kalustoa syksyllä"
        ),
        opinion=(
            "UUTINEN",
            "Juttu luettelee kalustomyynnin määrät ja aikataulun sekä taustoittaa "
            "ostajaehdokkaita neutraalisti.",
        ),
        claims=[
            "VR myy 33 dieselveturia, 8 sähköveturia ja 41 tavaravaunua.",
            "Ostajaehdokkaita on ilmoittautunut kymmenkunta.",
            "VR on myynyt kalustoa kolmen vuoden ajan.",
        ],
        queries=["VR kaluston myynti 2026", "VR huutokauppa veturit"],
        wikipedia=[wiki("VR-yhtymä")],
    ),
    story(
        id="2026-07-14-hikisia-oita-luvassa-lampo-ei-helita-edes-yolla",
        title="Hikisiä öitä luvassa – lämpö ei hellitä kaikkialla edes yöllä",
        summary=(
            "Sää on poutaista suurimmassa osassa Suomea, ja päivälämpötilat kohoavat "
            "20–26 asteeseen etelärannikolta Etelä-Lappiin. Pohjoisessa on "
            "pilvisempää, ja päivälämpötilat jäävät enimmäkseen 15–20 asteeseen. "
            "Lämpimien vesistöjen lähellä voi esiintyä trooppisia öitä."
        ),
        date="2026-07-14",
        time="06:37",
        category="Kotimaa",
        url="https://high.fi/rd.cfm?rid=976&sid=3223623389&src=rss",
        original_title=(
            "Hikisiä öitä luvassa – näillä alueilla lämpö ei hellitä edes yöllä"
        ),
        opinion=(
            "UUTINEN",
            "Sääennuste ja lämpötila-arviot esitetään neutraalisti ilman "
            "kirjoittajan omaa kantaa.",
        ),
        claims=[
            "Suurimmassa osassa Suomea päivälämpötilat ovat 20–26 astetta.",
            "Pohjoisessa päivälämpötilat jäävät enimmäkseen 15–20 asteeseen.",
            "Trooppisia öitä voi esiintyä lämpimien vesistöjen lähellä.",
        ],
        queries=[
            "trooppiset yöt Suomi ennuste heinäkuu 2026",
            "lämpötilaennuste 20–26 astetta",
        ],
        wikipedia=[wiki("Trooppinen yö")],
    ),
    story(
        id="2026-07-13-espoon-maksullinen-pysakointi-laajeni-timo-soini-arvostelee-paatosta",
        title="Espoon maksullinen pysäköinti laajeni – Timo Soini arvostelee päätöstä",
        summary=(
            "Espoon kaupunginhallitus on laajentanut maksullista tienvarsipysäköintiä "
            "viiteen kaupunkikeskukseen sekä metro- ja junaradan varren asemien "
            "ympäristöihin. Entinen ulkoministeri Timo Soini ilmoitti blogissaan "
            "olevansa päätöksestä hyvin vihainen ja vaati maksullisesta "
            "pysäköinnistä luopumista. Soini syytti Espoon kokoomuslaista johtoa "
            "punavihreiden kelkkaan lähtemisestä ja kertoi aikomuksestaan välttää "
            "maksullisia parkkipaikkoja."
        ),
        date="2026-07-13",
        time="21:39",
        category="Kotimaa",
        url="https://high.fi/rd.cfm?rid=9&sid=3223483314&src=rss",
        original_title="Espoon liikennemerkki herätti Timo Soinin raivostumisen",
        opinion=(
            "UUTINEN",
            "Juttu raportoi kaupunginhallituksen päätöksestä ja Soinin julkisesta "
            "reaktiosta. Suorat sitaatit nostavat sävyä, mutta kirjoittaja ei "
            "esitä omaa arviotaan.",
        ),
        claims=[
            "Maksullinen tienvarsipysäköinti laajeni Espoossa viiteen kaupunkikeskukseen.",
            "Timo Soini vaatii maksullisesta pysäköinnistä luopumista.",
            "Soini arvosteli päätöksestä Espoon kokoomuslaista johtoa.",
        ],
        queries=[
            "Espoo maksullinen pysäköinti 2026",
            "Timo Soini pysäköinti Espoo",
        ],
        wikipedia=[wiki("Espoo"), wiki("Timo Soini")],
    ),
    story(
        id="2026-07-13-autiotalossa-asuva-laura-sai-vihdoin-naapurin",
        title="Autiotalossa asuva Laura sai vihdoin naapurin",
        summary=(
            "Laura Kankaanpää asui vuoden ajan kerrostalossa ilman naapuria. Nyt hän "
            "ja hänen puolisonsa ovat päässeet muuttamaan uuteen asuntoon, jossa "
            "on naapureita. Taloyhtiö nousi aiemmin otsikoihin, koska sen 109 "
            "asunnosta vain yksi oli asuttuna. Kankaanpää ja hänen puolisonsa "
            "asuvat asunnossa vuokralla, ja hänen vanhempansa omistavat sen."
        ),
        date="2026-07-13",
        time="20:10",
        category="Kotimaa",
        url="https://high.fi/rd.cfm?rid=978&sid=3223465409&src=rss",
        original_title="Autiotalossa asuva Laura sai vihdoin naapurin",
        opinion=(
            "UUTINEN",
            "Juttu kertoo yksittäisen asukkaan kokemuksesta ja antaa taustatietoa "
            "asuntomarkkinatilanteesta ilman kirjoittajan omaa kannanottoa.",
        ),
        claims=[
            "Laura Kankaanpää asui vuoden ajan kerrostalossa ilman naapuria.",
            "Taloyhtiön 109 asunnosta vain yksi oli ollut asuttuna.",
            "Kankaanpää ja hänen puolisonsa asuvat asunnossa vuokralla, ja hänen vanhempansa omistavat sen.",
        ],
        queries=[
            "Tapanila tyhjä kerrostalo 109 asuntoa",
            "Laura Kankaanpää Tapanila naapuri",
        ],
        wikipedia=[wiki("Tapanila")],
    ),
    story(
        id="2026-07-13-poliisi-kiristi-ylinopeusvalvontaa-liikennevirhemaksut-lisaantyivat",
        title="Poliisi kiristi ylinopeusvalvontaa – liikennevirhemaksut lisääntyivät yli 80 prosenttia",
        summary=(
            "Poliisi kiristi viime kesänä ylinopeuksien valvontaa, minkä jälkeen "
            "määrättyjen liikennevirhemaksujen määrä kasvoi yli 82 prosenttia. "
            "Valvontaa tehostettiin erityisesti koulujen ja päiväkotien lähistöllä. "
            "Liikkuvien yksiköiden määrä yli kaksinkertaistui, ja niiden "
            "seurauksena määrättyjen maksujen määrä kasvoi lähes 123 prosenttia."
        ),
        date="2026-07-13",
        time="18:40",
        category="Keski-Suomi",
        url="https://high.fi/rd.cfm?rid=1173&sid=3223414005&src=rss",
        original_title=(
            "Poliisi kiristi ylinopeuksien valvontaa - seurauksena kasvu "
            "liikennevirhemaksujen määrässä"
        ),
        opinion=(
            "UUTINEN",
            "Juttu nojaa poliisin lukuihin valvonnan tehostamisesta ja sen "
            "seurauksista. Tulkinta on vähäistä ja sävy on raportoiva.",
        ),
        claims=[
            "Liikennevirhemaksujen määrä kasvoi yli 82 prosenttia valvonnan kiristämisen jälkeen.",
            "Liikkuvien yksiköiden määrä yli kaksinkertaistui.",
            "Valvontaa tehostettiin erityisesti koulujen ja päiväkotien lähellä.",
        ],
        queries=[
            "liikennevirhemaksut kasvu 82 prosenttia",
            "poliisi liikkuvat valvontayksiköt 2025",
        ],
    ),
]


def main() -> None:
    settings = Settings(
        articles_dir=ROOT / "uutiset",
        site_dir=ROOT / "site",
        state_path=ROOT / "state" / "processed.json",
    )
    articles_dir = settings.site_dir / "data" / "articles"
    articles_dir.mkdir(parents=True, exist_ok=True)
    for payload in STORIES:
        _write_json(articles_dir / f"{payload['id']}.json", payload)
    processor = NewsProcessor(settings, now=lambda: "2026-07-22T20:15:00Z")
    processor.rebuild_index()
    print(f"Kirjoitettu {len(STORIES)} näytejuttua ja data/index.json.")


if __name__ == "__main__":
    main()
