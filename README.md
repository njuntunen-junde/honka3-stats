# Kausiyhteenveto

Automaattisesti päivittyvä sivu kahden joukkueen (Honka 3 ja Kelohalot-50)
kauden 2026–2027 tilastoista, omina välilehtinään: pelatut ottelut,
koti/vieras-jako, kunkin ottelun kolme parasta pistemiestä, pelaajakohtaiset
tilastot (piste-keskiarvo, game-high, virheet, aloitusviisikko-%, voitto-%)
ja seuraavat ottelut.

**Sivu:** https://njuntunen-junde.github.io/honka3-stats/

## Miten se toimii

- `scrape.py` hakee tiedot [tulospalvelu.basket.fi](https://tulospalvelu.basket.fi/):sta
  Playwrightilla (sivu on React-sovellus, joten pelkkä HTTP-pyyntö ei riitä)
  jokaiselle `TEAMS`-listan joukkueelle erikseen ja tallentaa kaiken
  `data.json`-tiedostoon (`teams`-listana, yksi kohta per joukkue). Uuden
  joukkueen lisääminen = yksi rivi `TEAMS`-listaan.
- `render.py` lukee `data.json`:n ja kirjoittaa `index.html`:n, jossa jokainen
  joukkue on oma välilehtensä (ensimmäinen listassa on oletuksena auki).
- GitHub Actions -workflow (`.github/workflows/update.yml`) ajaa molemmat
  joka ilta klo 21:30 UTC (23:30/00:30 Suomen aikaa) ja committaa muutokset,
  jos jotain on muuttunut — eli käytännössä aina kun jompikumpi joukkue on
  pelannut ottelun samana iltana.
- Workflow voi ajaa myös manuaalisesti: **Actions → Päivitä Honka 3
  -yhteenveto → Run workflow**.

## Datalähde ja rajoitukset

Sivu lukee vain tulospalvelu.basket.fi:n julkisia, selaimessa renderöityjä
sivuja (sallittu heidän robots.txt:nsä mukaan — vain `/person/` on kielletty).
Se ei kutsu suoraan taustalla olevaa `koripallo-api.torneopal.net`-rajapintaa,
koska se host kieltää botit robots.txt:ssään.

Joidenkin otteluiden kokoonpanosivulta ei ole saatavilla pelaajakohtaisia
pisteitä (esim. jos ottelupöytäkirjaa ei ole täytetty) — näissä tapauksissa
sivu kertoo sen suoraan eikä arvaa lukuja.
