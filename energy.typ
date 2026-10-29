#set page(
  paper: "a4",
  margin: (top: 1.8cm, bottom: 1.8cm, left: 2cm, right: 2cm),
)

#set text(
  lang: "pl",
  size: 10pt,
  font: "Liberation Sans",
)

#set par(
  justify: true,
  leading: 0.6em,
)

#show heading: set text(fill: rgb("#1a365d"))
#show heading.where(level: 1): it => block(above: 1.1em, below: 0.5em)[
  #it
]

#align(center)[
  #text(size: 18pt, weight: "bold")[Analiza danych w językach R i Python] \
  #v(0.3em)
  #text(size: 14pt, weight: "medium", fill: rgb("#2b6cb0"))[
    Opis projektu: Monitor i analizator bilansu energii fotowoltaicznej
  ] \
  #v(0.2em)
  #text(size: 10pt, fill: rgb("#4a5568"))[
    Desktopowa aplikacja GUI (Python) | Dane: Pomiary PV i licznika + Rynek PSE
  ]
]

#v(0.6em)
#line(length: 100%, stroke: 0.5pt + rgb("#cbd5e0"))
#v(0.5em)

#block(
  fill: rgb("#f8fafc"),
  inset: (x: 12pt, y: 9pt),
  radius: 4pt,
  stroke: 0.5pt + rgb("#e2e8f0"),
  width: 100%,
  [
    #grid(
      columns: (1.2fr, 1fr),
      row-gutter: 0.6em,
      [*Imię i nazwisko:* Damian Pietryka], [*Nr albumu:* 177140],
      [*Rok studiów:* 4EF-DI AA], [*Grupa:* P3],
    )
  ],
)

#v(0.5em)

= 1. Cel projektu

Celem projektu jest stworzenie desktopowej aplikacji okienkowej w języku Python, służącej do rejestracji, bilansowania i analizy przepływów energii z instalacji fotowoltaicznej oraz dwukierunkowego licznika energii.

Narzędzie umożliwia badanie rzeczywistego profilu zużycia prądu w gospodarstwie domowym, wyznaczanie wskaźników autokonsumpcji oraz szacowanie kosztów i przychodów w oparciu o publiczne rynkowe ceny energii elektrycznej.

= 2. Źródła danych

Projekt łączy dane pomiarowe z instalacji użytkownika z otwartymi danymi rynkowymi:
- *Dane pomiarowe (IoT / Inwerter i licznik):* Szeregi czasowe produkcji energii z instalacji fotowoltaicznej oraz energii pobranej (import) i oddanej (export) do sieci elektroenergetycznej w interwałach czasowych.
- *Publiczne dane rynkowe:* Oficjalne rynkowe ceny energii elektrycznej (stawki RCE / RCEm) publikowane przez Polskie Sieci Elektroenergetyczne (PSE API) lub Towarową Giełdę Energii (TGE).

= 3. Główne funkcjonalności

Aplikacja realizuje następujące zadania:

- *Przeglądanie i filtrowanie pomiarów:* Eksploracja danych czasowych w tabeli z możliwością filtrowania po zakresach dat oraz agregacji do sum godzinowych, dobowych i miesięcznych.
- *Eksport wyników:* Zapis zagregowanych bilansów energii oraz podsumowań do pliku CSV.
- *Bilans energetyczny i wskaźniki:* Automatyczne wyliczanie całkowitej autokonsumpcji, stopnia samowystarczalności oraz bilansu netto wymiany z siecią.
- *Wizualizacja profili i trendów:* Wykresy nakładające krzywe produkcji PV na profil zużycia, wykresy bilansu import/export oraz rozkłady sezonowe.
- *Analiza finansowa:* Kalkulacja wartości oddanej i pobranej energii w oparciu o publiczne godzinowe lub miesięczne stawki rynkowe PSE.

= 4. Stos technologiczny

- *Język programowania:* Python 3
- *Interfejs użytkownika:* PyQt6 / PySide6 (natywna aplikacja desktopowa)
- *Przetwarzanie danych:* Pandas, NumPy
- *Wizualizacja danych:* Matplotlib (wykresy osadzone w oknie aplikacji)
- *Pobieranie danych rynkowych:* Requests (komunikacja z publicznym API PSE)
