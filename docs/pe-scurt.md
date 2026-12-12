# Relay, pe scurt

Pentru cine nu scrie cod și vrea să înțeleagă, în cinci minute, ce face relay.

## Ce este

Relay este un mod de lucru pentru Claude Code. Cu el construiești un program (un site, o aplicație) bucată cu bucată, pe parcursul mai multor zile, fără să pierzi firul.

## Ce problemă rezolvă

Claude are două limite pe care le simți repede:

1. **Uită tot când închizi conversația.** Mâine nu mai știe ce ați făcut azi. Rămâne doar ce e scris în fișiere.
2. **O conversație lungă costă mult.** La fiecare răspuns, Claude recitește toată conversația. Cu cât e mai lungă, cu atât fiecare răspuns consumă mai mult din abonament.

Fără o metodă, ajungi să plătești mult doar ca să-i reamintești unde ați rămas.

## Ideea: ca la cursa de ștafetă

La ștafetă nimeni nu aleargă toată cursa. Fiecare aleargă o bucată scurtă și dă bățul mai departe.

- Fiecare conversație cu Claude aleargă o bucată scurtă: construiește puțin, verifică, salvează.
- „Bățul” este un dosar cu câteva fișiere: ce s-a făcut, ce urmează, ce ai hotărât tu.
- Conversația următoare citește bățul și pornește exact de unde a rămas cea dinainte. Nu recitește discuțiile vechi.

## Cum arată, pas cu pas

1. Scrii `/relay` și ideea ta, cu vorbele tale. De exemplu: „Vreau o pagină cu proiectele mele, grupate pe categorii.”
2. Claude îți pune cel mult trei întrebări și îți arată un plan scurt.
3. Planul e împărțit în **felii**. O felie este o bucată mică, cu un rezultat pe care îl poți vedea, cam 40-50 de minute de lucru.
4. Claude construiește o felie, verifică dacă merge, o salvează. Apoi trece la următoarea.
5. Când conversația s-a umplut, scrie unde a rămas și se oprește. Următoarea conversație continuă de acolo.

## Cine ce face

| Cine | Ce face |
|---|---|
| Tu | spui ce vrei, răspunzi la întrebări, încerci rezultatul și spui dacă merge |
| Conversația care construiește | alege felia următoare, verifică fiecare rezultat, salvează |
| Ajutoarele | alți Claude, fiecare construiește câte o felie, în copia lui de lucru |
| Scripturile | programe mici care țin evidența: lista de felii, ordinea lor, cât a durat fiecare |

Seamănă cu un șantier: tu ești clientul, conversația care construiește e șeful de șantier, ajutoarele sunt echipele, iar scripturile sunt caietul de șantier.

## Comenzile

| Scrii | Ce se întâmplă |
|---|---|
| `/relay` și ideea ta | începe un plan nou |
| `/relay` | continuă de unde a rămas |
| `/relay questions` | îți arată întrebările strânse, numerotate; răspunzi într-un minut |
| `/relay report` și ce ai văzut | notează o problemă sau o dorință, cu vorbele tale, și o pune la rând |

Întrebările și problemele stau în conversații separate, ca să nu încarce conversația care construiește.

## Nou: merge și când nu ești acolo

Până acum, fiecare conversație se încheia cu „deschide o conversație nouă” și te aștepta. Dacă dormeai sau erai la serviciu, lucrul stătea. Într-o zi măsurată, a stat 9 ore din 24.

Acum conversațiile își predau singure ștafeta:

- O **tură** este o conversație care construiește. Când s-a umplut, scrie pe disc că a predat.
- Un **paznic** se uită din jumătate în jumătate de oră. Este o sarcină programată în aplicația Claude. Dacă tura lucrează, pleacă. Dacă tura s-a încheiat sau s-a blocat, pornește el tura următoare.
- Tu intri o dată pe zi: răspunzi la întrebările strânse și încerci ce s-a construit.

Paznicul oprește singur totul și te anunță o singură dată, dacă ceva merge prost:

- două ture la rând nu au terminat nimic;
- trei ture la rând s-au închis imediat după pornire;
- nu mai e nimic de lucrat;
- calculatorul a rămas pe baterie (atunci doar așteaptă).

O pornești cu vorbele „mergi mai departe fără mine”. Claude îți scrie în răspuns sarcina programată de creat: patru setări și un text scurt. O creezi o singură dată în aplicație sau îi spui „creeaz-o tu”. Calculatorul rămâne pornit, treaz și la priză, cu aplicația Claude deschisă.

O oprești oricând cu „stop”. Conversația care lucrează își termină felia, iar alta nu mai pornește.

## Cum vezi ce face

- Întrebi în orice conversație: „unde e conversația care construiește?”. Primești cine lucrează, de când și o legătură care o deschide.
- În aplicația de pe calculator, turele pornite de paznic stau la **Scheduled**. În lista obișnuită de conversații lipsesc.
- Pe telefon vezi o tură doar după ce pornești pentru ea **Remote Control**, din conversația ei. Aplicația face asta singură numai pentru conversațiile pornite de tine.

## Pagina planului

Din relay 4.2, planul are o pagină în browser. Spui „show me the plan” într-o conversație, iar Claude o pornește și îți dă legătura. Merge doar pe calculatorul tău și nu consumă tokeni.

- **Sus:** cine lucrează acum și trei numere pentru tine: întrebările deschise, deciziile provizorii de verificat, pașii pe care doar tu îi poți face.
- **Queue (coada):** feliile, în ordinea în care le ia Claude. Fiecare spune de ce așteaptă. Le muți cu mouse-ul, iar „Undo the last move” anulează ultima mutare.
- **Done:** ce s-a terminat, pe zile, cu dovada.
- **To decide:** întrebările care te așteaptă. Le răspunzi într-o conversație `/relay questions`.
- **Numbers:** câte un rând pe zi: ce s-a livrat, ce s-a refăcut, buguri, tokeni.

**Cu aspectul tău.** Culorile și fonturile se schimbă într-un singur fișier, `plan/<proiect>/page.css`. Îi poți cere lui Claude: „restyle the relay page with my design system, only in plan/<proiect>/page.css”. La actualizarea lui relay, fișierul tău rămâne neatins.

## Cât consumă

Abonamentul îți arată consumul ca procent, iar procentul depinde de abonament. De aceea relay îl măsoară și în **milioane de tokeni pe zi**. Un token este o bucățică de text, cam trei sferturi dintr-un cuvânt.

Un reper din proiectul pe care a fost construit relay: o zi de lucru înseamnă între 180 de milioane și 1,85 miliarde de tokeni. Cam 96% dintre ei sunt text recitit din memoria de scurtă durată, care costă de zece ori mai puțin.

## De ce poți avea încredere în rezultat

- „Gata” înseamnă verificat de ceva care chiar vede rezultatul: un test sau pagina deschisă în browser.
- Nimic nu se publică și nu se șterge fără acordul tău.
- Fiecare felie se salvează separat. Te poți întoarce oricând la o stare dinainte.
- Tu spui când o etapă merge la tine pe calculator. Acel moment se notează, cu versiunea exactă.

## Cuvintele, pe rând

| Cuvânt | Ce înseamnă |
|---|---|
| sesiune, conversație | o discuție cu Claude; când se închide, Claude nu mai ține minte nimic din ea |
| context | tot ce recitește Claude înaintea fiecărui răspuns |
| token | unitatea în care se numără textul și consumul |
| felie | o bucată mică din proiect, cu un rezultat vizibil |
| coadă | lista ordonată a feliilor care așteaptă |
| ajutor | alt Claude, care construiește o felie pentru conversația principală |
| tură | o conversație care ține ștafeta și construiește |
| ștafetă | dreptul de a lucra la plan, ținut într-un fișier |
| paznic | sarcina programată care pornește tura următoare |

Pagina completă, în engleză: [README](../README.md). Regulile ștafetei: [references/baton.md](../references/baton.md).
