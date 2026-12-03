# CulegPDF

Utilitar în consolă pentru extragerea linkurilor PDF din cataloage HTML și descărcarea lor cu Playwright/Chromium sau prin HTTP direct. Configurațiile publice ale site-urilor sunt în `sites/`.

**Versiunea actuală a fost testată pe Debian/WSL cu Python 3.13 și pe Windows nativ 64-bit cu Python 3.14.2.** Probele Windows au fost executate prin `powershell.exe`, pornit din WSL, cu un interpretor care a confirmat `sys.platform == "win32"`.

Toate căile din exemple sunt generice. Rulează comenzile din folderul proiectului și adaptează căile pentru propria bibliotecă. Folosește Python 3.10 sau mai nou.

## Instalare pe Debian / WSL

```bash
sudo apt update
sudo apt install python3 python3-venv python3-pip
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install --with-deps chromium
```

Ultima comandă descarcă Chromium și instalează bibliotecile de sistem necesare; poate solicita parola pentru `sudo`. Browserul nu este necesar pentru `download --dry-run`, extragerea HTML sau transportul HTTP direct. Inventarul `scribd-profile` folosește implicit Chromium fără cont. Testele locale folosesc browser simulat și nu necesită Chromium instalat.

În WSL, discul `D:` este accesibil prin `/mnt/d/`. Pune căile între ghilimele, mai ales dacă includ spații.

**Configurația verificată în WSL: profilul Chromium pe Linux, iar fișierele temporare de descărcare și PDF-urile finale pe discul Windows.** Opțiunile sunt independente:

- `--profile-dir /tmp`: folder de bază pentru un profil temporar nou, curățat la închidere.
- `--temp-dir "/mnt/d/CulegPDF/temporar"`: descărcările temporare și copia `.part`.
- `--dest "/mnt/d/CulegPDF/carti_pdf"`: PDF-urile finale.

Folosește și `TMPDIR=/tmp` la pornirea comenzii pentru temporarele interne ale Playwright/Chromium. Fără `--profile-dir`, profilul folosește directorul temporar al sistemului, care poate fi influențat de `TMPDIR`. Profilul Chromium pe discul Windows poate eșua la crearea `SingletonLock`. `--temp-dir` nu mai controlează locația profilului.

Fișierele temporare de descărcare pot sta și pe Linux; copierea PDF-ului în destinație funcționează între volume.

## Instalare pe Windows nativ — PowerShell

Instalează Python 3.10+ și verifică disponibilitatea comenzii `python` în PowerShell. Deschide PowerShell în folderul proiectului și rulează:

```powershell
python -c "import sys; print(sys.platform); print(sys.executable); assert sys.platform == 'win32'"
python -m venv .venv
.\.venv\Scripts\python.exe -c "import sys; print(sys.executable); assert sys.platform == 'win32'"
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe culegpdf.py --help
```

Nu este necesară activarea mediului virtual, deci nici schimbarea politicii PowerShell pentru scripturi. În exemplele următoare, pe Windows înlocuiește `python` cu `.\.venv\Scripts\python.exe` și căile `/mnt/d/CulegPDF/…` cu `D:\CulegPDF\…`. `TMPDIR=/tmp` și `--profile-dir /tmp` sunt specifice exemplelor Debian/WSL și se omit pe Windows nativ.

În proba Windows verificată, `py` nu era disponibil, dar `python` pornea Python de Windows. Dacă ai instalat doar launcherul `py`, poți folosi `py -3` în loc de `python` pentru verificarea inițială și crearea mediului. După creare, folosește explicit `.\.venv\Scripts\python.exe` pentru instalări, teste și descărcări.

## Teste și ajutor

```bash
python -m unittest discover -s tests -v
python culegpdf.py --help
python culegpdf.py extract --help
python culegpdf.py download --help
```

Testele nu contactează site-uri reale. Acoperă simularea fără scrieri/browser/rețea, recunoașterea numelor vechi, extragerea linkurilor relative, reîncercarea din aceeași listă, păstrarea linkurilor neîncercate, transferul între volume, refuzul suprascrierii, transportul HTTP, separarea profilului de transferuri și curățarea la excepție.

## Lista de linkuri și simularea

Fișierul de intrare este text UTF-8 (acceptă și BOM), cu un URL pe linie. Liniile goale și cele care încep cu `#` sunt ignorate; liniile identice sunt eliminate din memorie. Pentru linkuri relative adaugă `--base-url "https://exemplu.ro/"`. Numele PDF-ului trebuie să apară în calea URL-ului, de exemplu `/carti/carte.pdf`; endpointurile de tip `/download?id=123` nu sunt acceptate.

Exemplu de simulare în WSL:

```bash
TMPDIR=/tmp python culegpdf.py download \
  --list "/mnt/d/CulegPDF/linkuri.txt" \
  --dest "/mnt/d/CulegPDF/carti_pdf" \
  --temp-dir "/mnt/d/CulegPDF/temporar" \
  --profile-dir /tmp \
  --remaining "/mnt/d/CulegPDF/linkuri_ramase.txt" \
  --dry-run
```

Exemplu PowerShell pentru Windows nativ:

```powershell
.\.venv\Scripts\python.exe culegpdf.py download --list "D:\CulegPDF\linkuri.txt" --dest "D:\CulegPDF\carti_pdf" --temp-dir "D:\CulegPDF\temporar" --remaining "D:\CulegPDF\linkuri_ramase.txt" --dry-run
```

`--dry-run` citește lista și cel mult primii 5 octeți ai fișierelor candidate. Revine înainte de pornirea browserului, accesarea rețelei, crearea folderelor și scrierea raportului. Nu descarcă, nu redenumește și nu modifică PDF-uri; nici fișierul `--remaining` nu este scris. Parametrii `--temp-dir` și `--remaining` rămân obligatorii în CLI, inclusiv în simulare, dar nu sunt folosiți pentru scrieri.

Mesajele înseamnă:

- `EXISTĂ`: fișierul începe cu semnătura `%PDF-`; este acceptat și numele vechi `segmentURL_nume.pdf`, cu numele trunchiat la 160 de caractere.
- `LIPSEȘTE`: nu a fost găsit un PDF cu numele calculat; acesta poate exista sub alt nume, fiindcă nu se compară conținutul întregii biblioteci.
- `DE VERIFICAT`: URL invalid, nume repetat între URL-uri diferite sau eroare la citirea fișierului. Verifică manual aceste rânduri.

Validarea semnăturii nu garantează integritatea întregului PDF. Simularea nu verifică disponibilitatea linkurilor pe internet. Codul său de ieșire este `0` și când există linkuri lipsă ori de verificat; consultă mesajele și totalurile.

## Descărcare și schimbarea folderului

Folderul se alege la fiecare rulare prin `--dest`; nu este necesar să editezi codul sau configurația site-ului. Exemplu pentru un prim lot mic, după verificarea simulării:

```bash
TMPDIR=/tmp python culegpdf.py download \
  --list "/mnt/d/CulegPDF/linkuri.txt" \
  --dest "/mnt/d/CulegPDF/carti_pdf" \
  --temp-dir "/mnt/d/CulegPDF/temporar" \
  --profile-dir /tmp \
  --remaining "/mnt/d/CulegPDF/linkuri_ramase.txt" \
  --transport browser --limit 3
```

Absența lui `--dry-run` permite descărcarea. Pentru alt folder schimbă, de exemplu, `--dest` în `--dest "/mnt/d/Biblioteca/PDF"` sau, în Windows, `--dest "D:\Biblioteca\PDF"`. Programul creează folderul dacă lipsește. Alege o cale separată pentru lista rămasă, în afara folderului de PDF-uri, și păstrează o copie a listei inițiale.

`--limit` limitează numărul transferurilor încercate, nu numărul succeselor. Fără el sunt încercate toate linkurile eligibile. `--delay` este pauza în secunde (implicit `2`), iar `--timeout` este timpul de așteptare per operație de browser sau operație de rețea HTTP, în secunde (implicit `300`), nu o limită pentru durata întregului lot.

Pentru browser vizibil adaugă `--headed`; în WSL este necesar suport grafic. `--channel chrome` folosește Google Chrome deja instalat; implicit este `chromium`. `--headed`, `--channel` și `--profile-dir` se aplică numai transportului `browser`.

Pentru descărcare fără browser adaugă `--transport http`. Acest mod folosește biblioteca standard Python, nu pornește Chromium și nu execută JavaScript sau autentificarea din browser. Este o alegere explicită; programul nu schimbă automat transportul după o eroare. Un răspuns HTTP `200` nu garantează un PDF: dacă răspunsul nu începe cu `%PDF-`, programul refuză salvarea în destinație.

Fișierele existente nu sunt suprascrise. Un fișier cu numele țintă, dar fără semnătura PDF, blochează salvarea și necesită verificare manuală. Transferurile sunt validate în folderul temporar înainte de copierea în destinație; la o excepție în timpul copierii locale, fișierul incomplet este șters. O oprire forțată a procesului sau a sistemului poate lăsa fișiere parțiale; verifică-le manual înainte de reluare. Profilul de browser și transferurile temporare sunt curățate la închiderea normală a contextului.

## Reîncercarea linkurilor eșuate

La descărcarea reală, `--remaining` păstrează linkurile eșuate, invalide și încă neîncercate, inclusiv cele rămase după `--limit`. Lista este salvată înainte de deschiderea browserului și după fiecare încercare. `Ctrl+C` încearcă să o păstreze prin blocul de finalizare.

Reia folosind lista rămasă drept intrare și același folder de PDF-uri:

```bash
TMPDIR=/tmp python culegpdf.py download \
  --list "/mnt/d/CulegPDF/linkuri_ramase.txt" \
  --dest "/mnt/d/CulegPDF/carti_pdf" \
  --temp-dir "/mnt/d/CulegPDF/temporar" \
  --profile-dir /tmp \
  --remaining "/mnt/d/CulegPDF/linkuri_ramase.txt"
```

Este permis ca `--list` și `--remaining` să fie același fișier: intrarea este citită integral înainte de actualizare. Pe măsură ce transferurile reușesc sau PDF-urile sunt găsite pe disc, rândurile dispar din lista rămasă. Linkurile invalide și numele în conflict necesită corectare manuală. Poți adăuga mai întâi `--dry-run` la comanda de reluare pentru verificare fără modificări.

Coduri de ieșire la descărcare: `0` dacă nu mai sunt linkuri rămase, `1` dacă mai sunt linkuri sau apare o eroare, `130` la `Ctrl+C`. Argumentele invalide produc de regulă codul `2` prin `argparse`.

## Extragerea linkurilor și adăugarea unui site

Configurația inclusă se folosește astfel:

```bash
python culegpdf.py extract \
  --site sites/resurse-ortodoxe.json \
  --pages 1 \
  --limit-books 5 \
  --output linkuri.txt
```

Această comandă accesează rețeaua și scrie lista; subcomanda `extract` nu are `--dry-run`. Fără `--limit-books` vizitează toate paginile de cărți găsite în paginile de catalog cerute. Dacă nu găsește PDF-uri, lista de ieșire existentă nu este modificată.

Pentru alt site, creează `sites/site-nou.json`, adaptând aceste trei câmpuri:

```json
{
  "catalog": "https://exemplu.ro/carti/",
  "pagination": "https://exemplu.ro/carti/pagina/{page}/",
  "book_pattern": "/carte/"
}
```

`catalog` este prima pagină; `pagination` este modelul folosit de la pagina 2, cu substituția `{page}`; `book_pattern` este o expresie regulată aplicată atributelor `href` pentru a identifica paginile individuale ale cărților. Noul fișier este selectat prin `--site sites/site-nou.json`. Testează întâi cu `--pages 1 --limit-books 1` și inspectează lista, apoi rulează `download --dry-run` pe ea.

Extractorul caută linkuri `.pdf` în atributele HTML ale catalogului și ale paginilor de carte, inclusiv în atribute `onclick` simple. Rezolvă URL-urile relative și elimină duplicatele. Nu execută JavaScript; site-urile care generează linkurile dinamic, cer autentificare sau au protecții suplimentare pot necesita adaptarea codului. Configurația inclusă nu reprezintă o verificare curentă a site-ului.

## Verificarea practică în Debian / WSL

La 1 decembrie 2026 a fost verificat Chromium `141.0.7390.37`, întâi pe `about:blank`, cu profil pe Linux și descărcări pe discul Windows. Pagina a răspuns la evaluarea JavaScript `1 + 1` cu `2`, iar browserul s-a închis cu cod `0`.

Apoi a fost descărcat prin browser un singur PDF public, într-o destinație de probă goală: *Hieroteos Vlachos — O noapte în pustie, la Sfântul Munte Athos*, ID `p0rfl69mf`. Fișierul avea **445.585 octeți și 91 de pagini**. `pdfinfo` l-a deschis, iar `pdftoppm` a redat paginile **1 și 91** la 96 DPI, fără erori. Ambele imagini au fost inspectate vizual. Acest control verifică cele două pagini, nu toate cele 91.

A doua rulare, cu aceeași listă și destinație și cu `--dry-run`, a raportat **1 existent, 0 rămase**. SHA256, dimensiunile și timpii de modificare ai fișierelor probei au rămas neschimbați.

Această probă confirmă separarea profilului Linux de descărcările temporare și PDF-ul final de pe discul Windows. Proba distinctă pe Windows nativ este descrisă mai jos.

Pentru o verificare similară, folosește o listă locală cu un singur link și un folder gol, separat de bibliotecă:

```bash
TMPDIR=/tmp python culegpdf.py download \
  --list "/mnt/d/CulegPDF/proba-browser/linkuri_proba.txt" \
  --dest "/mnt/d/CulegPDF/proba-browser/pdf" \
  --temp-dir "/mnt/d/CulegPDF/proba-browser/temporar" \
  --profile-dir /tmp \
  --remaining "/mnt/d/CulegPDF/proba-browser/linkuri_ramase.txt" \
  --transport browser --limit 1 --delay 0 --timeout 120
```

Repetă comanda cu `--dry-run` pentru recunoașterea PDF-ului salvat. Dacă browserul este instalat în `.playwright/`, adaugă `PLAYWRIGHT_BROWSERS_PATH="$PWD/.playwright"` lângă `TMPDIR=/tmp`; altfel este folosită locația implicită Playwright. `DEBUG=pw:browser` activează detaliile pornirii în stderr și ajută la diagnosticarea erorilor înaintea mesajelor de cleanup.

Pentru redarea paginilor se pot instala utilitarele Poppler cu `sudo apt install poppler-utils`. Exemplu pentru PDF-ul de 91 de pagini din proba descrisă:

```bash
probe_folder=/mnt/d/CulegPDF/proba-browser
probe_pdf="$probe_folder/pdf/Hieroteos Vlachos - O noapte in pustie, la Sfantul Munte Athos.pdf"
pdfinfo "$probe_pdf"
pdftoppm -f 1 -l 1 -singlefile -r 96 -png "$probe_pdf" "$probe_folder/prima-pagina"
pdftoppm -f 91 -l 91 -singlefile -r 96 -png "$probe_pdf" "$probe_folder/ultima-pagina"
```

## Verificarea practică pe Windows nativ

La 1 decembrie 2026 a fost testat commitul `ee67489` într-o clonă Windows separată, folosind **Windows PowerShell 5.1**, **Python 3.14.2 AMD64**, **Playwright 1.56.0** și **Chromium 141.0.7390.37**. Instalarea, testele, transferul și redarea au fost executate prin PowerShell, cu Python de Windows; nu s-a folosit Python Linux pentru aceste probe.

Rezultatele observate:

- Python inițial și cel din `.venv\Scripts\python.exe` au confirmat platforma `win32`.
- Cerințele și Chromium s-au instalat, iar **15/15 teste locale au trecut**.
- Un singur URL cu `/p0rfl69mf/` a fost selectat din lista locală. Într-un folder nou și gol de pe D:, browserul a descărcat PDF-ul de **445.585 octeți și 91 de pagini**, cu cod de ieșire `0`.
- **PyMuPDF 2.2**, instalat numai pentru verificare în mediul virtual Windows, a deschis PDF-ul și a redat paginile **1 și 91** la **96 DPI**. Cele două imagini de **794 × 1123 pixeli** au fost inspectate vizual. Nu au fost verificate toate paginile.
- SHA256 al PDF-ului este `4ab2b17c740ed991abb20f57e7cb562e8256752152c1e70490ab2830e20c65cd`, identic cu fișierul descărcat în proba WSL.
- A doua rulare cu `--dry-run` a raportat **1 existent, 0 rămase**, cu cod `0`. SHA256, dimensiunile și timpii de modificare ai fișierelor probei au rămas neschimbați. Lista originală a rămas neschimbată, lista rămasă era goală, iar descărcările temporare au fost curățate.

Comenzile PowerShell de mai jos folosesc aceiași parametri verificați, cu căi generice. Pregătește lista locală înainte de rulare. Se creează o destinație nouă, separată de bibliotecă:

```powershell
$sourceList = 'D:\CulegPDF\linkuri.txt'
$selectedLinks = @(Get-Content -LiteralPath $sourceList -Encoding UTF8 | Where-Object { $_ -match '/p0rfl69mf/' })
if ($selectedLinks.Count -ne 1) { throw 'Lista trebuie sa contina exact un URL cu /p0rfl69mf/.' }
$probeRoot = Join-Path 'D:\CulegPDF-probe-windows' ('p0rfl69mf-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N').Substring(0,8))
New-Item -ItemType Directory -Path $probeRoot | Out-Null
$destination = Join-Path $probeRoot 'pdf'
New-Item -ItemType Directory -Path $destination | Out-Null
if (@(Get-ChildItem -LiteralPath $destination -Force).Count -ne 0) { throw 'Destinatia nu este goala.' }
$inputList = Join-Path $probeRoot 'linkuri_proba.txt'
$selectedLinks[0].Trim() | Set-Content -LiteralPath $inputList -Encoding UTF8
$downloadArguments = @(
  'download',
  '--list', $inputList,
  '--dest', $destination,
  '--temp-dir', (Join-Path $probeRoot 'temporar'),
  '--profile-dir', (Join-Path $env:TEMP 'CulegPDF-profiles'),
  '--remaining', (Join-Path $probeRoot 'linkuri_ramase.txt'),
  '--transport', 'browser', '--limit', '1', '--delay', '0', '--timeout', '120'
)
& .\.venv\Scripts\python.exe culegpdf.py @downloadArguments
if ($LASTEXITCODE -ne 0) { throw 'Descarcarea a esuat.' }
```

Profilul folosește directorul temporar Windows (`$env:TEMP`), iar descărcările temporare și PDF-ul final sunt pe D:. Pentru verificarea redării, instalează rendererul opțional; nu este o cerință a aplicației:

```powershell
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: PyMuPDF==2.2
if ($LASTEXITCODE -ne 0) { throw 'Instalarea rendererului a esuat.' }
$env:CULEGPDF_PROBE_ROOT = $probeRoot
@'
import hashlib
import os
from pathlib import Path
import sys
import pymupdf

assert sys.platform == 'win32'
root = Path(os.environ['CULEGPDF_PROBE_ROOT'])
files = list((root / 'pdf').glob('*.pdf'))
assert len(files) == 1, files
pdf = files[0]
before = hashlib.sha256(pdf.read_bytes()).hexdigest()
with pymupdf.open(pdf) as document:
    print('Pagini:', len(document))
    for number, name in [(0, 'prima-pagina.png'), (len(document) - 1, 'ultima-pagina.png')]:
        document.load_page(number).get_pixmap(dpi=96).save(str(root / name))
assert hashlib.sha256(pdf.read_bytes()).hexdigest() == before
print('SHA256:', before)
'@ | .\.venv\Scripts\python.exe -
if ($LASTEXITCODE -ne 0) { throw 'Redarea paginilor a esuat.' }
```

Inspectează `prima-pagina.png` și `ultima-pagina.png` din `$probeRoot`. Apoi repetă verificarea pe exact aceeași destinație:

```powershell
& .\.venv\Scripts\python.exe culegpdf.py @downloadArguments --dry-run
if ($LASTEXITCODE -ne 0) { throw 'Simularea a esuat.' }
```

Rezultatul observat în proba Windows a fost:

```text
EXISTĂ: Hieroteos Vlachos - O noapte in pustie, la Sfantul Munte Athos.pdf
1 linkuri: 1 existente, 0 rămase.
DRY-RUN: fără rețea, browser, redenumiri sau scrieri de fișiere.
```

## Inventarul unei pagini Scribd

`scribd-profile` citește numai lista de încărcări din URL-ul `/user/ID/nume/uploads`, în ordinea paginii. Păstrează titlul, ID-ul și URL-ul documentului; deduplică după ID inclusiv linkurile cu alt subdomeniu sau alt titlu în URL. Implicit citește doar prima pagină fără să deruleze; cu `--all-pages` (numai cu citirea prin browser) derulează lista aceluiași profil până la sfârșitul paginării, fără a vizita recomandări sau alte profiluri. O pagină blocată, o autentificare obligatorie, o listă neidentificată sau aparent goală produc o eroare și cod `1`, fără un inventar fictiv de zero documente.

Instalează cerințele actualizate (`python -m pip install -r requirements.txt`). Verificarea PDF folosește `pypdf`, inclusiv pe Windows. Deschide structura documentului în mod strict și citește paginile și fluxurile lor; nu se limitează la `%PDF-`. PDF-urile criptate, fără pagini ori care nu pot fi citite sunt „de verificat”. Aceasta verifică deschiderea cu un parser, fără a garanta redarea vizuală a fiecărei pagini.

Simulare Debian/WSL:

```bash
.venv/bin/python culegpdf.py scribd-profile \
  --url "https://www.scribd.com/user/123456789/Profil-exemplu/uploads" \
  --dest "/mnt/d/Biblioteca/PDF" \
  --dry-run
```

Simulare PowerShell:

```powershell
.\.venv\Scripts\python.exe culegpdf.py scribd-profile `
  --url "https://www.scribd.com/user/123456789/Profil-exemplu/uploads" `
  --dest "D:\Biblioteca\PDF" `
  --dry-run
```

**Această simulare poate accesa rețeaua pentru pagina profilului.** Citește biblioteca, progresul și rapoartele existente, dar nu creează directoare, nu salvează asocieri sau rapoarte și nu descarcă documente. `download --dry-run` își păstrează comportamentul anterior, fără rețea și fără browser.

Cititorul implicit este Chromium fără cont și fără interfață grafică; necesită browserul instalat prin Playwright. `--session` nu este necesar pentru inventarul public. Implicit, programul așteaptă apariția listei cel mult `--timeout` secunde după încărcarea DOM-ului, fără să apese „Load more” sau să deruleze pagina (cu `--all-pages` derulează lista aceluiași profil până la sfârșitul paginării). Structura recunoscută este `.auto__profiles_view_all`, cu titlul `Uploads by …`, urmat de `.content > .document_grid > ul.document_cells`. Titlurile cărților sunt citite din `.under_title`, fără etichetele cardului și numele uploaderului. Sunt acceptate și linkurile de pe subdomenii Scribd. Pentru HTML static poți alege explicit `--reader http`. Un `Client Challenge` real este raportat distinct și oprește imediat citirea; o listă încă neapărută ori o structură necunoscută produc un mesaj separat după timeout. Selectorii pot necesita actualizare dacă Scribd schimbă pagina.

În `--dest` sunt căutate recursiv fișierele cu extensia `.pdf`, indiferent de majuscule. Potrivirea manuală compară titlul cu numele fără extensie, ignorând majusculele, tratând `_` ca spațiu și comprimând spațiile repetate, păstrând numerele de clasă, volum și ediție. Transformarea se aplică doar la comparație; numele fișierelor pe disc nu se modifică. Numai o potrivire unică în ambele sensuri care se deschide ca PDF este „existent”. Mai multe fișiere cu același nume normalizat, nume doar asemănătoare sau cu litere lipsă, titluri identice între ID-uri diferite, fișiere deteriorate sau o asociere salvată către un fișier absent sunt „de verificat”; terminalul arată candidații și motivul. Documentele fără candidați sunt „lipsește” până la o asociere explicită.

Pentru o carte redenumită adaugă, repetabil:

```bash
.venv/bin/python culegpdf.py scribd-profile \
  --url "https://www.scribd.com/user/123456789/Profil-exemplu/uploads" \
  --dest "/mnt/d/Biblioteca/PDF" \
  --associate "987654321=/mnt/d/Biblioteca/PDF/subfolder/Numele meu.pdf" \
  --dry-run
```

În PowerShell folosește `--associate "987654321=D:\Biblioteca\PDF\Numele meu.pdf"`. Asocierea prevalează față de nume și este verificată la fiecare rulare; nu redenumește și nu modifică PDF-ul. În simulare este doar în memorie. La o rulare reală se salvează în progres; două ID-uri nu sunt acceptate ca existente pe baza aceluiași fișier.

### Descărcarea oficială și reluarea

Descărcarea reală folosește numai controalele oficiale disponibile în sesiunea Scribd a utilizatorului. Furnizează prin `--session` un fișier `storage_state` exportat separat dintr-un context Playwright în care ești deja autentificat (prin `context.storage_state(path=...)`). Programul nu importă automat profilul Chrome/Windows, nu cere parola în terminal și nu salvează modificările sesiunii. Ține exportul în `.local/` sau în afara repository-ului; acesta conține date private de autentificare. În WSL folosește Chromium pentru Linux; căile Windows către biblioteca PDF se traduc în `/mnt/c/…` sau `/mnt/d/…`.

Exemplu pentru primul document lipsă eligibil, numai după review-ul simulării și pregătirea sesiunii:

```bash
PLAYWRIGHT_BROWSERS_PATH="$PWD/.playwright" .venv/bin/python culegpdf.py scribd-profile \
  --url "https://www.scribd.com/user/123456789/Profil-exemplu/uploads" \
  --dest "/mnt/d/Biblioteca/PDF" \
  --session ".local/scribd-session.json" \
  --limit 1
```

Variabila `PLAYWRIGHT_BROWSERS_PATH` este necesară doar când browserul este instalat în `.playwright/`. Pentru instalarea implicită, omite variabila.

```powershell
.\.venv\Scripts\python.exe culegpdf.py scribd-profile `
  --url "https://www.scribd.com/user/123456789/Profil-exemplu/uploads" `
  --dest "D:\Biblioteca\PDF" `
  --session ".local\scribd-session.json" `
  --limit 1
```

`--limit` numără transferurile încercate din coada documentelor lipsă; documentele existente sau ambigue nu consumă limita. Documentele sunt procesate unul câte unul, cu `--delay 2` implicit și `--timeout 45` secunde per operație. Lipsa sesiunii, abonamentul necesar, opțiunea indisponibilă, alt format decât PDF și transferurile eșuate sunt raportate. Programul acceptă un transfer PDF direct ori un dialog oficial identificat unic cu opțiune PDF. Nu deduce endpointuri private și nu cumpără un abonament. Dacă interfața oficială nu este recunoscută, refuză transferul și explică motivul. Acest traseu necesită verificare într-o sesiune reală; testele locale folosesc browser simulat.

Fiecare transfer este așteptat până la terminare și verificat ca PDF înainte de salvare. Numele este curățat pentru Windows/Linux și scurtat; la o coliziune se încearcă sufixul `[ID]`. Nici acesta nu este suprascris dacă există. PDF-urile manuale își păstrează numele și conținutul. La lipsă de spațiu sau o limitare explicită detectată, lotul se oprește. O oprire forțată a sistemului poate lăsa temporare `.culegpdf-*` în destinație; verifică-le înainte de reluare.

Progresul JSON se salvează atomic înainte de coadă și după fiecare rezultat, implicit în `.local/scribd/<hash-destinație>.json`. Poți alege alt fișier cu `--state /cale/privată/progres.json`; un progres pentru altă destinație este refuzat. Reluarea verifică din nou existența și deschiderea PDF-urilor asociate; o reușită veche în jurnal nu este suficientă. Pentru reluare rulează aceeași comandă, eventual întâi cu `--dry-run`.

La fiecare rulare reală sunt create/actualizate în `--dest`:

- `linkuri_cu_probleme.txt`: un URL de document pe linie, fără duplicate, pentru deschidere manuală.
- `raport_probleme.csv`: coloanele UTF-8 `titlu,url,motiv`, cu escapare CSV pentru virgule și ghilimele din titluri.

Rapoartele sunt actualizate după fiecare problemă și după o recuperare verificată, inclusiv la `Ctrl+C`. Problemele nerezolvate se păstrează între rulări, chiar dacă documentul nu mai apare în pagina curentă. CSV-ul existent permite recuperarea problemelor și dacă alegi alt `--state`. Un URL dispare numai după ce documentul curent este găsit/descarcat și deschis ca PDF. Documentele lipsă încă neîncercate rămân în progres și în inventar; lista cu probleme conține ambiguitățile și erorile constatate. Terminalul arată la final numărul de linkuri cu probleme rămase și calea listei. Codul este `0` pentru o coadă rezolvată, `1` pentru probleme/documente rămase sau eroare și `130` la întrerupere. Simularea reușită întoarce `0`, chiar dacă identifică lipsuri sau ambiguități, și afișează problemele numai în terminal.

Actualizarea fiecărui fișier de raport este atomică; cele două rapoarte și progresul nu formează o tranzacție comună. La lipsă de spațiu nu se poate garanta scrierea raportului în destinație, dar se încearcă mai întâi salvarea progresului separat. Nu șterge progresul și CSV-ul înainte de reluare.

### Extensia locală folosită ca referință

Au fost citite manifestul, licența MIT și sursele relevante din Scribd Downloader Premium v2.9.0, fără copierea extensiei în proiect și fără modificarea ei. Manifestul Chrome MV3 solicită, între altele, `tabs`, `scripting`, `downloads`, `storage` și acces la toate URL-urile. Extensia identifică ID-ul din segmentele URL `doc/document/embeds/read/book/audiobook` sau din metadatele `al:ios:url`; titlul provine din pagina documentului și poate fi memorat local.

„External Download” deschide `https://scribd.vdownloaders.com/`, injectează cod care completează formularul cu URL-ul Scribd și urmărește butoane/pagini către `ilide.info`, apoi un link PDF. URL-ul documentului este trimis formularului terț; numele documentului este transmis codului injectat pentru numirea fișierului. Nu este un API documentat în fișierele analizate, ci automatizarea unei interfețe terțe. Nu am activat-o și nu i-am trimis URL-uri sau sesiuni în probe. Licența MIT a extensiei nu documentează drepturile, condițiile sau limitele serviciului terț; din aceste fișiere nu se poate confirma că serviciul acceptă automatizare pentru documentele tale autorizate. Inventarul și coada funcționează independent de el.

## Fișiere locale și Git

Repository-ul conține codul, testele, configurațiile publice din `sites/`, `requirements.txt`, documentația și `.gitignore`.

Mediul virtual, browserul local, cache-urile Python, PDF-urile, listele text locale (cu excepția `requirements.txt`), jurnalele, fișierele `.part`/`.tmp` și artefactele de probă sunt excluse prin `.gitignore`. Pentru date locale în alte formate sau foldere cu alte nume, extinde excluderile înainte de staging. Descărcarea bibliotecii și publicarea pe GitHub sunt acțiuni separate de commitul local.
