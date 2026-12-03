# Sources for `data/anac/`

All content here is public regulatory text from the Brazilian civil aviation authority (ANAC) and one government
news note. No airline customer-service material was used. Collected on **2026-12-01**.

## Is Resolution 400 in force?

**Yes, as far as the official sources show.** The ANAC legislation page for Resolução nº 400, de 13 de dezembro de 2016
is titled "(Texto compilado)", was last modified on 2026-11-25, and lists no revoking norm. Art. 45 of the text only
revokes older norms (IAC 2203-0399, Resoluções 130, 138, 141, 196 and others), never Resolução 400 itself. ANAC's own
passenger pages (modified in November 2026) still apply "Resolução nº 400/2016".

A search result earlier in the session hinted at a "new Resolução 400". That was a news item about the 2016 original
(signed by the then Diretor-Presidente) and not a replacement. Nothing fetched says Resolução 400 was replaced.

## Amendments found

The official page has no separate "alterada por" list. This list is read from the amendment notes inside the compiled text:

| Amending norm | Date | What it changed in Res. 400 |
|---|---|---|
| Resolução nº 434 | 27.06.2017 | art. 41, art. 43, and the fines Annex |
| Resolução nº 692 | 21.09.2022 | added art. 5, item V |
| Resolução nº 800 | 09.03.2026 | added art. 5 item VI, art. 18 item IV and paragraphs 2 and 3; transformed art. 18 paragraph 1 |
| **Resolução nº 813** | **23.09.2026** | rewrote art. 20 and art. 27, added art. 26 sole paragraph, added arts. 25-A, 25-B, 27-A, 27-B, **revoked art. 27 item I** (communication assistance after 1 hour) |

**Latest amendment: Resolução nº 813, de 23 de setembro de 2026.**

Effective date of Res. 813 (secondary source, see below): 26 October 2026 for most of it, and 25 November 2026 for the
changes to art. 20. Both dates are before the collection date, so the compiled text fetched on 2026-12-01 is the
text in force. This effective-date information comes from the text of "Resolução nº 819, de 23 de outubro de 2026"
(which amends only the entry-into-force clause of Res. 813), read on a third-party DOU mirror (Atlas Público), not on an
ANAC page. Marked **to confirm** against the Diário Oficial da União. Res. 819 does not change any rule text of Res. 400.

## URLs fetched

| # | URL | Used for | Result |
|---|---|---|---|
| 1 | https://www.anac.gov.br/assuntos/legislacao/legislacao-1/resolucoes/resolucoes-2016/resolucao-no-400-13-12-2016 | full compiled text of Res. 400 (`resolucao-400.md`) | OK, fetched in a browser. Page last modified 2026-11-25 13h12 |
| 2 | https://www.gov.br/anac/pt-br/assuntos/passageiros/anac_passageiro/atrasos-cancelamentos-negativa-de-embarque-e-assistencias | delay, cancellation, denied boarding, material assistance (`passenger-rights.md`, page 1) | OK. Published 2026-11-11, modified 2026-11-19 |
| 3 | https://www.gov.br/anac/pt-br/assuntos/passageiros/anac_passageiro/alteracoes-da-viagem-e-reembolso | 24-hour withdrawal, refund, rebooking (`passenger-rights.md`, page 2) | OK. Published 2026-11-11 |
| 4 | https://www.gov.br/anac/pt-br/assuntos/passageiros/anac_passageiro/bagagem | baggage (`passenger-rights.md`, page 3) | OK. Published 2026-11-11 |
| 5 | https://www.gov.br/portos-e-aeroportos/pt-br/assuntos/noticias/2026/09/atrasos-e-cancelamentos-novas-regras-ampliam-informacoes-aos-passageiros | news note on Res. 813 (`passenger-rights.md`, page 4). Ministry of Ports and Airports, not ANAC | OK. Published 2026-09-23 |
| 6 | https://www.gov.br/anac/pt-br/assuntos/passageiros/anac_passageiro/conheca-seus-direitos | index of the passenger-rights pages, used to find #2 to #4 | OK (index only, not copied) |
| 7 | https://atlaspublico.com.br/regulacao/dou/resolucao-n-819-de-23-de-outubro-de-2026-875326 | effective dates of Res. 813 (see above) | OK. Third-party mirror of the DOU, **not an official page** |

## Fetches that failed or were not usable

- `https://www.anac.gov.br/acesso-a-informacao/perguntas-frequentes/passageiros/atrasos-cancelamentos-pretericao-e-assistencia-material`
  (the older ANAC FAQ page): redirects to a login screen at `.../faq-antiga/...`. Not fetched and **not used**. This old FAQ
  (found in search snippets) still described a 1-hour communication tier, which Res. 813 revoked. Do not cite it.
- `https://www.gov.br/anac/pt-br/assuntos/passageiros/direitos-do-passageiro` (guessed URL): returned a human-verification
  challenge. Not bypassed. The pages above were found through ANAC's own "Conheça seus direitos" index instead.
- `https://www.gov.br/anac/pt-br/assuntos/passageiros` (landing page): content loads dynamically and came back empty. Not used.
- `https://www.anac.gov.br/.../resolucoes-2026/resolucao-no-813-23-09-2026` (guessed URL): page does not exist. The text of
  Res. 813 itself was therefore not read on its own page; its effect is read from the amendment notes in the compiled Res. 400.
- Command-line downloads (curl, PowerShell) of the ANAC page were reset by the server, so the pages were read in a browser.

## How the files were produced

- Text was read from the rendered page in a browser (plain-text extraction), then written into Markdown by hand.
  **The wording of the norm and of the passenger pages is unchanged.** What was changed:
  - `resolucao-400.md`: one `## Art. N` heading was added per article, chapters and sections became `#` headings, and the
    article number was kept at the start of each article's first paragraph as published. The fines Annex table became a
    Markdown table. The ANAC page banner ("publicado ... última modificação ...") was moved into the header.
  - `passenger-rights.md`: page titles and navigation, images, and the contact footer were dropped. Bullet lists were
    marked as Markdown lists. Section titles became `##` headings.
- `resolucao-400.md` has **49** articles: 1 to 45, plus 25-A, 25-B, 27-A and 27-B (a test checks the count).
- Amendment annotations such as "(Redação dada pela Resolução nº 813, de 23.09.2026)" are kept in the text, because they
  show which parts are recent.
- **Checked on 2026-12-03:** every paragraph of `resolucao-400.md` was compared with the live ANAC page (spacing aside)
  and the wording is identical. The only lines not on the page are the added `## Art. N` and `# ANEXO` titles; the table of
  fines was not part of the comparison.
- `passenger-rights.md` was not checked against a second copy. If an exact quote from it matters, compare it with the
  live pages.
