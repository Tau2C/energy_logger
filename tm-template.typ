// Szablon sprawozdania dla Technik Multimedialnych (odpowiednik tm-sprawozdanie.sty)
// Katedra Informatyki i Automatyki, Politechnika Rzeszowska

#let TMblue = rgb(10, 70, 135)
#let TMkia = rgb(0, 60, 130)        // #003c82
#let TMweii = rgb(74, 159, 164)
#let TMweiiLight = rgb(237, 247, 248)
#let TMkiaLight = rgb(239, 244, 250) // #eff4fa
#let TMgray = rgb(245, 246, 248)
#let TMshadow = rgb(210, 214, 220)
#let TMline = rgb(185, 190, 198)

#let srodtytul(title) = {
  v(4pt)
  text(size: 12pt, weight: "bold", underline(title))
  v(5pt)
}

#let pozycja(nazwa, wartosc) = [
  *#nazwa:* #wartosc \
]

#let jezyk(val) = pozycja("Język programowania", val)
#let biblioteki(val) = pozycja("Wykorzystane biblioteki", val)
#let aplikacje(val) = pozycja("Wykorzystane aplikacje", val)
#let parametr(nazwa, wartosc) = pozycja(nazwa, wartosc)

#let danewejsciowe(body) = {
  srodtytul("Dane wejściowe")
  body
  v(9pt)
}

#let parametry(body) = {
  srodtytul("Parametry zadane")
  body
  v(9pt)
}

#let zalozenia(body) = {
  srodtytul("Założenia i ograniczenia")
  body
  v(9pt)
}

#let schematmetody(..kroki) = {
  srodtytul("Schemat działania metody")
  enum(..kroki)
  v(5pt)
}

#let podrysunek(img, podpis, width: 100%) = [
  #align(center)[
    #image(img, width: width)
    #v(2pt)
    #text(size: 8.5pt)[#podpis]
  ]
]

#let project(
  student: "",
  album: "",
  grupa: "",
  data: "",
  przedmiot: "Techniki multimedialne",
  podtytul: "Laboratorium",
  naglowek_dok: none,
  laboratoriumnr: "1",
  cwiczenie: "",
  wariant: "",
  logo-dir: "logo",
  body,
) = {
  set document(title: cwiczenie, author: student)
  set page(
    paper: "a4",
    margin: (top: 1.8cm, bottom: 2.2cm, left: 2.2cm, right: 2.2cm),
    footer: context {
      let page-num = counter(page).display("1")
      align(center, text(size: 9pt, fill: luma(100), page-num))
    }
  )

  set text(
    font: ("New Computer Modern", "DejaVu Serif"),
    size: 11pt,
    lang: "pl",
  )

  set par(
    justify: true,
    leading: 0.55em,
    spacing: 0.55em,
  )

  // Ochrona jednoliterowych wyrazów na końcu wiersza (sierotki)
  show regex("(?i)(^|\\s)([aiouwz]) "): m => m.text.slice(0, -1) + sym.space.nobreak

  // Numeracja nagłówków z kropką po numerze: 1. , 1.1.
  set heading(numbering: (..nums) => {
    nums.pos().map(str).join(".") + "."
  })

  show heading.where(level: 1): it => {
    v(1.2em, weak: true)
    text(size: 14pt, weight: "bold", it)
    v(0.6em, weak: true)
  }

  show heading.where(level: 2): it => {
    v(1.0em, weak: true)
    text(size: 12.5pt, weight: "bold", it)
    v(0.5em, weak: true)
  }

  // Formatowanie podpisów rysunków i tabel
  show figure.where(kind: image): set figure(supplement: "Rys.")
  show figure.where(kind: table): set figure(supplement: "Tab.")
  show figure.where(kind: raw): set figure(supplement: "Listing")
  set figure.caption(separator: [. ])
  show figure.caption: it => text(size: 10pt, it)

  // Formatowanie bloków kodu źródłowego
  show raw.where(block: true): it => {
    set text(size: 9pt)
    block(
      fill: TMgray,
      stroke: 0.5pt + TMline,
      inset: 8pt,
      radius: 2pt,
      width: 100%,
      it,
    )
  }

  // --- NAGŁÓWEK PIERWSZEJ STRONY ---
  grid(
    columns: (auto, 1fr, auto),
    align: (left + horizon, center + horizon, right + horizon),
    image(logo-dir + "/kia_header_tight.png", height: 1.45cm),
    [
      #text(size: 15pt, weight: "bold", hyphenate: false)[#przedmiot] \
      #v(0.45em)
      #text(size: 12pt)[#podtytul]
    ],
    image(logo-dir + "/weii_header_tight.png", height: 1.45cm),
  )

  v(0.20em)
  line(length: 100%, stroke: 1.15pt + TMkia)
  v(0.76em)

  align(center)[
    #if naglowek_dok != none [
      #text(size: 13pt, weight: "bold")[#naglowek_dok] \
    ] else [
      #text(size: 13pt, weight: "bold")[Sprawozdanie nr #laboratoriumnr] \
    ]
    #v(0.52em)
    #text(size: 16.5pt, weight: "bold")[#cwiczenie]
    #if wariant != "" [
      \ #v(0.32em)
      #text(size: 12pt, weight: "bold")[Wariant: #wariant]
    ]
  ]

  v(0.42em)

  // Metryczka studenta
  rect(
    fill: TMkiaLight,
    width: 100%,
    inset: 7pt,
    radius: 0pt,
    stroke: none,
    [
      #set text(size: 11pt)
      #grid(
        columns: (17%, 29%, 15%, 39%),
        gutter: 6pt,
        [*Student:*], [#student], [*Nr albumu:*], [#album],
        [*Grupa:*], [#grupa], [*Data:*], [#data],
      )
    ]
  )

  v(0.62em)
  line(length: 100%, stroke: 1.15pt + TMkia)
  v(0.78em)

  body
}
