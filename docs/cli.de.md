# Die CLI und die API

Die API deckt ab, was die Seiten tun, und das Kommandozeilenwerkzeug
`biwak` nutzt sie. Sie ist für Skripte, für Leute, die gerne im Terminal
arbeiten, und für Agents, die für dich arbeiten. Die Seite dazu findest
du in den Einstellungen unter „API-Tokens und die Kommandozeile“.

## Tokens

Ein Token ist ein persönlicher Schlüssel für Skripte. Auf der Seite
API-Tokens gibst du ihm einen Titel und wählst „nur lesen“ oder „lesen
und schreiben“. Das Secret wird einmal gezeigt; kopiere es dann. Ein
Token sieht genau, was du siehst (das Token von Kund:innen nur, was
Kund:innen sehen), schreibt unter deinem Namen und läuft 30 Tage nach
dem Tag seiner letzten Verwendung ab, oder drei Tage nach dem Tag, an
dem du es erstellt hast, wo deine Organisation Single Sign-on verlangt
([Anmelden](sign-in.de.md)); es funktioniert bis zum Ende dieses Tages.
„Widerrufen“ beendet es jederzeit.

## Integrationen

Eine Integration ist das Konto eines Werkzeugs, das ohne Aufsicht mit
Biwak arbeitet, etwa ein Serverjob, der jeden Tag To-dos erstellt und
prüft, ob sie erledigt wurden. Sie hat einen Namen und ein Bild (ohne
eines einen Stecker), kann sich nicht anmelden, und was sie tut,
erscheint unter ihrem Namen, in der Aktivität und in den
Benachrichtigungen. Admins erstellen Integrationen unter Personen,
„Integrationen“, oder mit `biwak integrations create`.

- **Ihre Tokens** werden auf ihrer Seite erstellt („Neues Token…“, oder
  `biwak integration-tokens create INTEGRATION TITEL --access
  read|write`), nur lesen oder lesen und schreiben; das Secret wird
  einmal gezeigt. Sie laufen nie ab, und Single Sign-on begrenzt sie
  nicht.
- **Wurde ein Token 30 Tage nicht verwendet**, bekommen die Admins eine
  Mail mit einem Link zur Seite seiner Integration, einmal, und wieder
  erst, nachdem er verwendet wurde und wieder stillsteht. Widerrufe
  einen Token dort („Widerrufen…“) oder mit `biwak integration-tokens
  delete TOKEN`, wenn er nicht mehr gebraucht wird.
- **Ihre Projekte:** Admins fügen sie auf der Personenseite eines
  Projekts oder mit `biwak members add` hinzu. Dort sieht und tut sie,
  was Mitarbeitende tun, auch Internes; ausserhalb davon nichts. Wer
  die Personen eines Projekts verwaltet, kann sie entfernen.
- **Niemand gibt ihr Arbeit:** Sie wird nicht zugewiesen, nicht
  erwähnt, von Check-ins nicht gefragt und ist in keinem Team, und sie
  bekommt keine Benachrichtigungen. Sie zählt nicht als jemand, der sich
  um ein Projekt kümmert.
- **Deaktivieren** auf ihrer Seite oder mit `biwak integrations
  deactivate` widerruft ihre Tokens; wieder aktiviert, braucht sie
  einen neuen. Verwaltet wird sie nur dort, auch ihr Name: `biwak
  people activate`, `deactivate` und `rename` lehnen sie ab. Abwesend
  ist sie nie.

## Die CLI installieren

Mit [uv](https://docs.astral.sh/uv/):

```sh
uv tool install 'git+https://github.com/matthiask/biwak#subdirectory=cli'
biwak login https://biwak.example.org --write
```

`biwak login` öffnet den Browser, bittet dich zu bestätigen und
speichert ein Token (`--read` für eines, das nur liest). `BIWAK_URL` und
`BIWAK_TOKEN` gehen dem gespeicherten Login vor, für Skripte.

Befehle und Optionen mit Tab vervollständigen, einmal pro Shell:

```sh
echo 'eval "$(biwak completion bash)"' >> ~/.bashrc     # bash
echo 'eval "$(biwak completion zsh)"' >> ~/.zshrc       # zsh
biwak completion fish > ~/.config/fish/completions/biwak.fish   # fish
```

Im Terminal sind Titel Links auf ihre Seite in Biwak. Erwähnungen in
Titeln erscheinen als Name, wie auf den Seiten.

## Ein paar Beispiele

```sh
biwak projects
biwak projects --discover
biwak todos --mine --due overdue
biwak todos --mine --started
biwak todos create LIST "Zelt bestellen" --due 2026-12-01 --starts 2026-11-28 --assign 3
biwak lists add-from-text LIST plan.md --preview
biwak todos complete TODO
biwak checklists --item TODO
biwak checklists tick TODO 2
biwak todos --assignee 7
biwak todos --list LIST --mine
biwak todos --list LIST --group none
biwak todos assign 12 13 14 --to 7 --replace
biwak todos comment TODO "Der Plan" --attach plan.pdf
biwak comments --item TODO
biwak comments create --item MESSAGE "Einverstanden"
biwak comments update COMMENT "Der neue Text"
biwak comments delete COMMENT
biwak checkins due
biwak checkins answer QUESTION "Mit dem Launch beschäftigt"
biwak checkins update QUESTION --time 08:30 --people 3 --people 7
biwak messages create PROJECT "Kick-off" "Wir beginnen am Montag" --also 12
biwak docs tell DOC --also 12 --note "Bitte schau es dir an"
biwak lists create PROJECT "Launch"
biwak lists copy LIST --to PROJECT --shift 7
biwak lists merge LIST --into TARGET --confirm KEY
biwak projects --templates
biwak projects create "Website" --template 5 --member 12
biwak items move ITEM --to PROJECT --confirm KEY
biwak items history ITEM
biwak items show-to-clients ITEM
biwak items trash ITEM
biwak items restore ITEM --show-to-clients
biwak trash --project PROJECT
biwak docs versions DOC
biwak docs restore-version DOC VERSION
biwak projects archive PROJECT
biwak projects merge PROJECT --into TARGET --confirm KEY
biwak files move 31 32 --project PROJECT --folder 30
biwak files trash 33 34 --project PROJECT
biwak search Zelt
biwak lantern --unread
biwak lantern --mark-unread ITEM
biwak lantern --all --until 2026-12-10T09:30:00.123Z
biwak forwarded file 21 --todo LIST
biwak invitations create dora@example.net eve@example.net --name "Dora Example" --name "Eve Example" --project 4 --project 7 --message "Wir führen unsere To-dos jetzt hier."
biwak invitations
biwak people --inactive
biwak people --left
biwak people activate 12 13 --mail
biwak people deactivate 14
biwak projects --all --inactive-todos
biwak people reset-sign-in 12
biwak teams show 3
biwak integrations create "Newsletter outreach"
biwak integration-tokens create 21 "Workbench production" --access write
biwak feed --team 3
biwak todos --team 3
biwak settings --language de
```

Die Zahlen sind die IDs in den Adressen der Seiten. Jeder Befehl nimmt
`--json`. Zeiten sind in der Zeitzone deines Biwak, wie auf den Seiten.
Einträge, die für Kund:innen sichtbar sind, sind mit
**[clients]** markiert: Prüfe das, bevor du etwas schreibst, das
Kund:innen lesen könnten; wer dort kommentiert, antwortet, etwas
veröffentlicht oder Leute abonniert, bekommt zudem den Hinweis „Clients
can see this“. Kund:innen sehen weder die Markierung noch den Hinweis:
Alles, was sie sehen, ist für sie sichtbar (`--json` sagt weiterhin
`visible_to_clients`). Was über die CLI und die API geschrieben wird,
tut, was die Seiten tun: Es hält dieselben Ereignisse fest und sendet
dieselben Benachrichtigungen. Die Ausgabe der CLI und ihre Hilfe sind
auf Englisch.

Wo die Seiten zuerst fragen würden (etwas Kund:innen zeigen, ein
Verschieben zeigt Kund:innen etwas, ein Verschieben in ein anderes
Projekt fügt Leute hinzu oder entfernt sie, Projekte oder Listen zusammenführen), hält ein Befehl an und sagt, weshalb, und mit welcher
seiner Optionen es trotzdem weitergeht (`--show-to-clients`,
`--confirm`). Beim Zusammenführen und beim Verschieben in ein anderes
Projekt nennt er einen Schlüssel für `--confirm`: Damit führt er
zusammen oder verschiebt, was er gesagt hat, und hält wieder an, wenn
sich seither etwas geändert hat. Was er nicht annehmen
kann, benennt er mit der Option oder
dem Argument, aus dem es kam (`--due: Input should be a valid date…`).

Ein Befehl mit mehreren IDs (`biwak todos assign 12 13 14`, `biwak todos
obsolete 12 13`, `biwak todos keep 12 13`, `biwak files move 31 32`)
ändert alle oder, wenn sich eine davon nicht ändern lässt, keine.

`biwak docs update` speichert nicht über eine neuere Version, die
jemand inzwischen gespeichert hat. Einen Kommentar bearbeiten oder
nochmals antworten tut dasselbe mit `--version` und der `version` dessen,
was du gelesen hast (`--json`): Hat sich der Text seither geändert, ist
zum Beispiel eine Checkbox abgehakt, wird es abgelehnt, statt das
rückgängig zu machen (`biwak comments update COMMENT "Der neue Text"
--version VERSION`).

Teams sind eine Abkürzung der Webseiten: Der Name eines Teams in einem
Text oder unter den Zugewiesenen, über die CLI, die API oder eine
Antwort per Mail geschickt, wird nicht aufgelöst. `biwak teams show
TEAM` zeigt seine Mitglieder; schicke stattdessen diese. Mitarbeitende
filtern nach einem Team: `biwak feed --team TEAM` zeigt, was seine
Mitglieder getan haben, `biwak todos --team TEAM` die To-dos, die einem
von ihnen zugewiesen sind.

`biwak --help` zeigt die Befehle: eine Gruppe pro Sache in der Mehrzahl
(`biwak todos`, `biwak lists`, `biwak messages`, …), die allein sie
auflistet (`biwak lists --project 4`) und die Verben `show`, `create`,
`update` und `delete` hat und eigene (`biwak todos complete`); `biwak
GROUP --help` zeigt die einer Gruppe. Das
[README](https://github.com/matthiask/biwak/tree/main/cli) der CLI hat
mehr Beispiele.

## Agent-Skills

Die CLI bringt Skills für [Claude Code](https://claude.com/claude-code)
mit, die häufige Arbeiten über `biwak` erledigen. Verknüpfe sie einmal
mit deinem Claude Code, und wieder, wenn `biwak` neue bringt:

```sh
biwak skills install
biwak skills
```

- **biwak-triage:** was dich braucht: die ungelesenen Einträge der
  Laterne, die To-dos, die in den nächsten 7 Tagen fällig sind, und die
  Check-ins, die auf deine Antwort warten, gruppiert in handeln, warten und im Auge behalten. Als gelesen
  markiert es nur, wenn du darum bittest.
- **biwak-from-mail:** eine Mail (eingefügt oder als `.eml`-Datei) als
  To-do oder Mitteilung, mit ihren Anhängen.
- **biwak-weekly-summary:** die letzten 7 Tage eines Projekts; als
  interne Mitteilung gepostet nur, wenn du darum bittest (von
  Kund:innen: sichtbar für die Kund:innen des Projekts).
- **biwak-handover:** die offenen To-dos von jemandem, der geht oder
  abwesend ist, Projekt für Projekt übergeben.

Sie schlagen vor und schreiben nur, was du bestätigt hast; Neues ist
intern, ausser du bestätigst, dass Kund:innen es sehen dürfen. Ein
Upgrade von `biwak` aktualisiert sie.

## Die API

Die API liegt unter `/api/v1/` auf deinem Biwak, mit ihrer Dokumentation
unter `/api/v1/docs` (wenn du angemeldet bist). Schicke das Token als
Bearer-Token im Header `Authorization`. Texte sind Markdown, auch als
HTML zurückgegeben, und Listen sind mit einem Cursor seitenweise.
