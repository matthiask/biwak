# To-dos

Ein To-do ist eine Sache, die zu tun ist. Es gehört zu einer Liste, die
zu einem Projekt gehört. Mitarbeitende erstellen Listen mit „Neue Liste“
auf der Seite des Projekts: mit Titel, Beschreibung und ob sie als Liste
oder als Board erscheint. Tippe `@` in den Titel oder die Beschreibung,
um eine Person zu erwähnen, auch beim Bearbeiten oder Kopieren einer
Liste; der Titel zeigt „@“ und ihren Namen.

## Listen und Gruppen

- **To-do hinzufügen** öffnet ein Formular in der Liste: Titel,
  Notizen, Zugewiesene, ein Beginn und eine Fälligkeit und wie es sich
  wiederholt. <kbd>Ctrl</kbd>+<kbd>Enter</kbd> fügt es hinzu und
  beginnt das nächste, <kbd>Esc</kbd> schliesst das Formular.
- **Aus Text hinzufügen:** Ziehe eine Markdown- oder Textdatei (`.md`,
  `.txt`) auf die Seite einer Liste oder auf eine Liste auf der Seite
  des Projekts, oder wähle „Aus Text hinzufügen…“ im Menü „Mehr“ der
  Liste, um einen Text einzufügen oder eine Datei zu wählen.
  Überschriften werden zu Gruppen (eine Überschrift mit dem Namen einer
  bestehenden Gruppe fügt dort hinzu), Listenpunkte zu To-dos (`- [x]`
  als erledigte), und was unter einem Punkt eingerückt ist, zu seinen
  Notizen, verschachtelte Punkte als Checkliste; Dateien auf der ersten
  Zeile eines Punkts kommen auch in seine Notizen. Ein Text ohne
  Listenpunkte gibt ein To-do pro Zeile. Die Vorschau zeigt, was
  hinzukommt, bevor du „12 To-dos hinzufügen“ drückst; dort kannst du
  auch eine andere Liste wählen. Bis zu 500 To-dos und 200 KB auf
  einmal. Kund:innen fügen neue Gruppen nur in Listen hinzu, die sie
  erstellt haben. Wer die Liste beobachtet („Alles“ unter ihren
  „Benachrichtigungen…“) und wer in den To-dos erwähnt wird (die
  Schreibweise `[@Ada](person:12)`; ein einfaches „@Ada“ bleibt Text,
  ebenso die Schreibweise mit Backslash oder als Code, auch im Titel),
  bekommt eine Benachrichtigung für alle („Ada hat 12 To-dos
  hinzugefügt.“), nicht eine pro To-do. Kund:innen hören nur von To-dos,
  die sie sehen. Eine Erwähnung in einer Überschrift ist keine: Die
  Gruppe heisst „Frag @Ada“. Eine Überschrift kann keine Dateien
  haben: Verschiebe sie unter einen Listenpunkt. Die Benachrichtigung
  zählt die To-dos, die noch in der Liste sind. Eines, das vor der Mail
  in den Papierkorb kommt, erwähnt niemanden mehr; eines, das in eine
  andere Liste verschoben wird, erreicht die darin Erwähnten weiterhin,
  solange sie es dort sehen, und zählt für sie.
- **Gruppen** sind Karten in einer Liste, jede mit ihrem Namen als
  Überschrift („Neue Gruppe“); die To-dos ausserhalb von Gruppen kommen
  zuerst, in einer eigenen Karte. Das „…“ neben dem Namen einer Gruppe
  bearbeitet sie (ihren Namen und eine Farbe, die ihre Karte und
  Überschrift markiert), verschiebt sie nach oben oder unten (ohne Maus)
  oder entfernt sie; beim Entfernen bleiben ihre To-dos. Ziehe eine
  Gruppe an ihrem Griff, um sie mit ihren To-dos zu verschieben.
- **Reihenfolge:** Ziehe ein To-do an seinem Griff, um es innerhalb der
  Liste oder in eine andere ihrer Gruppen zu verschieben. Klicke mehrere
  Griffe an, um mehrere To-dos zu wählen und sie zusammen zu ziehen. In
  eine andere Liste und ohne Maus nimmst du „Verschieben nach…“ im Menü
  „Mehr“ des To-dos.
- **Board:** „Board“ zeigt die Gruppen als Spalten, „Liste“ geht
  zurück, für diesen Besuch. Wie sich eine Liste öffnet, ist ihr
  „Anzeigen als“ unter „Liste bearbeiten…“ in ihrem Menü „Mehr“ (Liste oder Board). Ziehen zwischen
  Spalten verschiebt das To-do in diese Gruppe und benachrichtigt, wer
  es abonniert hat oder die Liste beobachtet (siehe
  [Benachrichtigungen](notifications.md)). Haben die Spalten
  keinen Platz, nimmt das Board die Breite des Fensters und scrollt
  seitwärts.
- **Filter:** „Filter“ oben in der Liste (öffnet sich, wenn du darauf
  zeigst) zeigt nur die To-dos, die
  jemandem mit To-dos in der Liste, dir oder niemandem oder
  (Mitarbeitende) jemandem in einem Team zugewiesen sind, in der Liste und auf dem
  Board, und in einer Liste mit Gruppen nur eine Gruppe oder die To-dos
  ausserhalb von Gruppen („Keine Gruppe“); ein Klick auf den Titel einer
  Gruppe zeigt sie allein, und „To-do hinzufügen“ fügt dort in sie
  hinzu. Eine Zeile unter dem Titel sagt, was gesetzt ist; „Filter
  zurücksetzen“ zeigt wieder alle. Nach Zuweisung gefiltert bleiben die
  Gruppen; „Erledigt“ zählt nur die passenden. Ziehen geht weiterhin: Ein To-do landet neben
  dem, neben das du es ziehst.
- **Erledigt:** Die zuletzt erledigten To-dos stehen unter der Liste,
  unter „Erledigt (N)“, die neuesten zuerst; „Mehr anzeigen“ fügt
  ältere hinzu.
- **Archivieren:** Fertige Listen kommen mit „Archivieren“ im Menü
  „Mehr“ der Liste oder in der Befehlspalette aus dem Weg; „Archivierung
  aufheben“ holt sie zurück. Eine archivierte Liste bleibt lesbar, fehlt
  aber bei den Listen des Projekts (unter den Listen führt „3
  archivierte Listen“ zu ihnen, am Ende der To-dos des Projekts), bei
  deinen To-dos, im Kalenderlink und bei den Vorschlägen
  der Palette, und ihre wiederkehrenden To-dos wiederholen sich nicht.
  Es kommen keine To-dos dazu, auch nicht verschoben, ebenso in einem
  archivierten Projekt. Nichts wird automatisch archiviert. To-dos werden erledigt, nicht
  archiviert.
- **Kopieren:** „Kopieren…“ im Menü „Mehr“ der Liste (Mitarbeitende)
  kopiert ihre offene Arbeit in dieses oder ein anderes Projekt: die
  Beschreibung, die Gruppen und die offenen To-dos mit ihren Notizen,
  Checklisten, Anhängen und Wiederholungsregeln. Keine erledigten
  To-dos, Kommentare oder Abonnent:innen. Zugewiesene bleiben:
  Mitarbeitende, die nicht in diesem Projekt sind, werden hinzugefügt
  (deaktivierte als inaktive Mitglieder, für die Übergabe);
  Kund:innen, die die Kopie nicht sehen werden, fallen weg.
  Deaktivierte bleiben zugewiesen, wo sie die Kopie sehen. Der Dialog
  nennt sie vorher (`biwak lists copy` braucht für sie `--confirm`). Die Fälligkeiten bleiben, verschieben sich um eine
  Anzahl Tage oder fallen weg. Die Kopie behält den Titel der Liste, mit
  „(Kopie)“, wenn das Projekt eine Liste mit diesem Namen hat, und ist
  intern, ausser du hakst „Für Kund:innen sichtbar“ an (was vorher
  nachfragt). Personen, die du im Titel der Kopie erwähnst und die im
  Titel der Liste nicht erwähnt waren, werden benachrichtigt; die schon
  erwähnten nicht.
- **In ein anderes Projekt verschieben:** „In ein anderes Projekt verschieben…“ im Menü
  „Mehr“ der Liste verschiebt sie mit allem darin: To-dos, Kommentare,
  Reaktionen, Verlauf und öffentliche Links. Zugewiesene bleiben:
  Mitarbeitende, die nicht in diesem Projekt sind, werden hinzugefügt;
  Kund:innen und Abonnent:innen, die sie dort nicht sehen werden, fallen
  weg. Der Dialog nennt sie vorher und fragt nach, wenn Kund:innen dort
  sie sehen würden, oder alle Mitarbeitenden, wenn sie aus einem
  eingeschränkten Projekt kommt. Ändert sich das, bevor du bestätigst
  (jemand wurde inzwischen zugewiesen), wird nichts verschoben und er
  fragt nochmals. Ihre Aktivität zieht mit ins neue Projekt; die
  Aktivität des alten Projekts behält eine Zeile, „hat Launch nach
  Website verschoben“. Einzelne To-dos werden nur zwischen den Listen
  ihres Projekts verschoben.
- **Mit einer anderen Liste zusammenführen:** „Mit einer anderen Liste
  zusammenführen…“ im Menü „Mehr“ der Liste (Mitarbeitende) verschiebt
  ihre Gruppen und To-dos, auch erledigte und die im Papierkorb, in eine
  andere aktive Liste desselben Projekts und legt die leere Liste in den
  Papierkorb, von wo sie wiederhergestellt werden kann. Die Gruppen
  kommen nach denen der anderen Liste, in ihrer Reihenfolge (eine Gruppe
  gleichen Namens bleibt daneben); To-dos ohne Gruppe kommen nach denen
  der anderen Liste. Jedes To-do behält Kommentare, Verlauf,
  Zugewiesene, Abonnent:innen, Daten und Wiederholung. Wer der Liste
  gefolgt ist, folgt der anderen. Der Dialog sagt vorher, was verschoben
  wird und was sich für Kund:innen ändert: Eine interne Liste, die mit
  einer für Kund:innen sichtbaren zusammengeführt wird, zeigt ihnen ihre
  Gruppen und To-dos; umgekehrt sehen sie sie nicht mehr und ihre Zuweisungen werden
  entfernt. Ändert sich das, bevor du bestätigst, passiert nichts und er
  sagt, was er jetzt tut. Die Aktivität beider Listen sagt „hat Launch
  tasks mit Launch zusammengeführt“; niemand wird benachrichtigt, ausser
  bei To-dos, die gerade aus einem Text hinzugefügt wurden und deren
  Benachrichtigung noch nicht ging: Wer die andere Liste beobachtet,
  hört von denen, die mit dem Zusammenführen kamen („Ada hat 12 To-dos
  hinzugefügt.“). Eine
  Liste eines anderen Projekts wird nicht angeboten: Verschiebe die
  Liste zuerst dorthin („Verschieben nach…“).

## Mehrere auf einmal ändern

In einer Liste (auch als Board) und auf der To-do-Seite kannst du
To-dos auswählen und zusammen zuweisen, verschieben oder datieren, zum
Beispiel, wenn jemand geht und die To-dos an jemand anderen gehen:

- **Auswählen:** <kbd>Ctrl</kbd>-Klick (<kbd>⌘</kbd>-Klick auf einem
  Mac) auf ein To-do nimmt es in die Auswahl auf oder heraus,
  <kbd>Shift</kbd>-Klick wählt alles ab dem zuletzt angeklickten. Mit der
  Tastatur wählt <kbd>x</kbd> die aktuelle Zeile (<kbd>j</kbd>/<kbd>k</kbd>
  bewegen), <kbd>Shift</kbd>+<kbd>↓</kbd>/<kbd>↑</kbd> wählt weiter. Ein
  einfacher Klick öffnet das To-do wie immer. <kbd>Esc</kbd> oder
  „Auswahl aufheben“ leert die Auswahl.
- **Zuweisen…** in der Leiste unten öffnet ein Formular: Wähle die
  Personen (angeboten werden nur die, die jedem gewählten To-do
  zugewiesen werden können, und die bereits Zugewiesenen, damit „Statt
  der bisherigen Zugewiesenen“ eine deaktivierte Person behalten kann)
  und ob sie „Statt der bisherigen
  Zugewiesenen“ kommen; sonst werden sie hinzugefügt. Jede neue
  zugewiesene Person bekommt eine Benachrichtigung für alle („Ada hat
  dir 23 To-dos zugewiesen“), auch über Projekte hinweg und in der
  täglichen Zusammenfassung. Wer herausgenommen wird, erfährt es nicht.
  Liegt eines der To-dos im Papierkorb oder kannst du es nicht mehr
  sehen, ändert sich nichts, und das Formular sagt es. Jemanden
  herausnehmen geht pro To-do.
- **Verschieben…** verschiebt sie, erledigte auch, in eine Liste oder
  eine ihrer Gruppen, an den Anfang oder ans Ende, nebeneinander. Staff
  wählen zuerst das Projekt, auch ein anderes, dann die Liste oder „Neue
  Liste“ (benannt nach der Liste, aus der sie kommen, oder „Verschobene
  To-dos“; später umbenennen), für Kund:innen sichtbar, wenn die Listen,
  aus denen sie kommen, es sind und das Projekt Kund:innen hat. Bevor interne
  To-dos in eine Liste kommen, die Kund:innen sehen, oder sichtbare in
  ein anderes Projekt, dessen Kund:innen sie nicht sahen, fragt das
  Formular vorher und sagt, was Kund:innen sehen werden; in eine
  interne Liste werden sie einfach verschoben, für Kund:innen
  verborgen wie mit dem Schalter. „Verschieben nach…“ eines To-dos
  tut dasselbe. In ein anderes Projekt sagt das Formular
  zuerst, wer dort hinzugefügt wird und wer die To-dos dort nicht sieht
  (Zuweisungen und Abonnements fallen weg) und ob alle Mitarbeitenden
  sie dort sehen werden (aus einem eingeschränkten Projekt); Kommentare und Verlauf
  kommen mit, und das Projekt, das sie verlassen, zeigt eine Zeile in
  seiner Aktivität („hat 23 To-dos nach Pläne in Website verschoben“).
  Kund:innen verschieben innerhalb des Projekts und nur To-dos eines
  Projekts. Verschieben in eine andere Liste oder ein anderes Projekt
  benachrichtigt nur die, die die Liste beobachten („Alles“ unter ihren
  „Benachrichtigungen…“), einmal für alle To-dos.
- **Fälligkeit…** gibt allen dieselbe Fälligkeit („Ein Datum setzen“;
  Startdaten bleiben, also kann sie nicht vor einem davon liegen),
  verschiebt ihre Daten um eine Anzahl Tage („Verschieben um“, Startdaten
  und „Wiederholt sich bis“ mit, auch bei einem über sein Ende hinaus
  verschobenen To-do; bei To-dos ohne Fälligkeit nur
  „Wiederholt sich bis“; nicht über 20 Jahre ab heute hinaus, ein schon
  weiter entferntes Datum verschiebt sich aber mit) oder entfernt sie („Entfernen“, die Startdaten mit). Wer sie
  abonniert hat, erfährt es einmal für alle („Ada hat die Daten von 23
  To-dos geändert“).

Jede Änderung gilt für alle oder keines: Liegt eines der To-dos im
Papierkorb oder kannst du es nicht mehr sehen, ändert sich nichts.

`biwak todos assign 12 13 14 --to 7 [--replace]`, `biwak todos move 12
13 --list 5 [--group 8] [--confirm KEY] [--show-to-clients]` (`--confirm` mit dem
Schlüssel, den der Befehl nennt, in ein anderes Projekt, wenn du
gelesen hast, wer hinzugefügt wird und wegfällt;
`--show-to-clients` für interne To-dos in eine Liste, die Kund:innen
sehen, wenn du gelesen hast, was sie sehen werden) und `biwak todos dates 12 13 --due 2026-12-20`
(oder `--shift 7`, `--remove`) tun dasselbe.

## Ein To-do

Hake die Checkbox in einer Zeile an, um es zu erledigen
(<kbd>Shift</kbd>+<kbd>x</kbd> in der aktuellen Zeile), oder öffne das
To-do und drücke „Erledigen“. „Wieder öffnen“ macht es rückgängig. Alle,
die ein To-do sehen, können es erledigen, und es ist dann für alle
Zugewiesenen erledigt. Der Haken springt auf, der Titel wird
durchgestrichen und die Zeile blendet aus; das letzte offene To-do einer
Liste bekommt einen kleinen Funkenregen und „Alles erledigt.“ (nicht,
wenn dein System reduzierte Bewegung eingestellt hat).

Ein To-do, das nicht mehr erledigt wird, ist **hinfällig**: „Als
hinfällig markieren“ in seinem Menü „Mehr“ (oder in der Befehlspalette)
schliesst es ab, ohne dass es als erledigt zählt. Wer ein To-do
erledigen kann, kann es auch als hinfällig markieren; „Wieder öffnen“
macht es rückgängig. Es steht bei den erledigten, durchgestrichen und
mit „Hinfällig“, und seine Seite sagt, wer es wann markiert hat. Ein
wiederholtes To-do, das als hinfällig markiert wird, erzeugt kein
nächstes: die Serie endet. Ein hinfälliges To-do zu erledigen (über die
API, das CLI) macht es erledigt, und ein wiederholtes erzeugt dann sein
nächstes.

Die Seite des To-dos zeigt seine Angaben (zugewiesen an, fällig am,
beginnt am, Wiederholung, wann und von wem es erstellt wurde) und
Notizen. Klicke darauf, auf den Titel oder auf „Bearbeiten“
(<kbd>e</kbd>), um sie an Ort und Stelle zu ändern; „Speichern“ oder
„Abbrechen“ geht zurück. Um Personen zu wählen, tippe ins Feld: Die
Liste zeigt, wer passt, <kbd>↑</kbd>/<kbd>↓</kbd> und <kbd>Enter</kbd>
wählen, das × bei einem Namen entfernt ihn. Mit der Tastatur erreicht
<kbd>←</kbd> am Anfang des Felds die Namen: <kbd>←</kbd>/<kbd>→</kbd>,
<kbd>Home</kbd> und <kbd>End</kbd> bewegen zwischen ihnen,
<kbd>Delete</kbd> oder <kbd>Backspace</kbd> entfernt den, auf dem du
bist, und Tippen geht zurück ins Feld. Speichern ändert nur, was
du geändert hast: Hat jemand inzwischen Personen zugewiesen oder das
Datum verschoben, bleibt das. Wurde das To-do inzwischen erledigt (auch
wenn es seither wieder geöffnet wurde), geht eine geänderte Wiederholung
an das nächste, das jetzt wiederholt, und die Seite sagt es.

- **Titel und Notizen.** Notizen sind Markdown. Eine Checkliste darin
  (Zeilen, die mit `- [ ]` beginnen) lässt sich an Ort und Stelle
  abhaken, und die Zeilen der Liste zeigen, wie viel erledigt ist.
- **Zugewiesene:** beliebig viele. Du kannst Personen zuweisen, die das
  To-do sehen können. Mitarbeitende, die nicht Mitglied des Projekts
  sind, werden Mitglied, wenn du sie zuweist. Kund:innen können nur
  Mitglieder zuweisen. Solange jemand zugewiesen ist, kann die Person
  das To-do nicht „Nicht mehr abonnieren“ (stattdessen „Zuweisung an
  mich aufheben“). Wird jemand aus dem Projekt entfernt, verliert die Person
  ihre offenen To-dos darin; ebenso, wenn sie ein To-do sonst nicht mehr
  sehen kann, etwa weil seine Liste vor Kund:innen verborgen oder es in
  eine interne Liste verschoben wird (wieder zeigen weist sie nicht
  wieder zu). Der Verlauf zeigt es, niemand wird benachrichtigt. Erledigte To-dos behalten sie, bis sie wieder geöffnet werden: Dann verliert die Zuweisung, wer sie nicht mehr sieht. Deaktivierte Personen
  bleiben zugewiesen, bis jemand ihre To-dos übergibt; ihr Profilbild
  ist ausgegraut und „(inaktiv)“ folgt ihrem Namen. Für neue Zuweisungen
  werden sie nicht angeboten, bleiben aber, wenn du die anderen änderst.
- **Fällig am:** ein Datum. Überfällige To-dos sind markiert. Daten, die
  du eingibst (Fälligkeit, Beginn, „Wiederholt sich bis“), liegen
  höchstens 20 Jahre von heute entfernt; weiter wird als Tippfehler
  abgelehnt.
- **Beginnt am:** für Arbeit, die noch nicht beginnen kann, ein Beginn
  (das Feld vor der Fälligkeit); er braucht eine Fälligkeit, darf nicht
  danach liegen, und wer die Fälligkeit entfernt, entfernt ihn mit.
  Zeilen zeigen beides („3.–7. Dez.“). Bis es beginnt, bleibt das To-do
  aus deiner aktuellen Arbeit draussen: Meine To-dos, die To-do-Seite
  und der Start (auch dessen „Warten auf andere“) zeigen es am Ende unter
  „Beginnt später (N)“, zugeklappt, bis du es öffnest. Listen, das Board
  und die Suche zeigen es wie immer.
- **Wiederholen:** siehe unten.

Unter den Notizen stehen die Kommentare, mit Reaktionen (ein schnelles
Emoji oder ein kurzer Text) und Anhängen ([Mitteilungen, Dokumente und
Dateien](files.de.md)). Tippe `@`, um eine Person zu erwähnen; sie wird
benachrichtigt und abonniert
([Benachrichtigungen](notifications.de.md)). Liegt das To-do inzwischen im
Papierkorb oder kannst du es nicht mehr sehen, wenn du einen Kommentar
(oder eine Änderung) sendest, wird nichts gespeichert und das Formular
behält deinen Text. Nach dem Senden öffnet sich die Seite bei deinem
Kommentar.

Deine eigenen Kommentare haben ein Menü „…“: **Kommentar bearbeiten…**
ändert den Text, wann immer du willst; der Kommentar zeigt dann
„bearbeitet“ neben seinem Datum (mit der Maus darüber siehst du, wann).
Eine Datei, die du herausnimmst, wird einen Tag später gelöscht, ausser
die Notizen des To-dos oder ein anderer Kommentar zeigen sie bis dahin.
**Kommentar löschen…** fragt zuerst und entfernt dann seinen Text und
seine Reaktionen, seine angehängten Dateien einen Tag später; an seiner
Stelle bleibt
„Gelöschter Kommentar“ mit deinem Namen und dem Datum, damit die
Antworten danach verständlich bleiben; er zählt nicht mehr zu den
Kommentaren. Die Kommentare anderer kann
niemand bearbeiten oder löschen. Bearbeiten und Löschen sagt denen, die
dem Eintrag folgen, nichts, und Mails, die schon verschickt sind,
bleiben, wie sie waren. Eine Erwähnung, die du beim Bearbeiten
hinzufügst, benachrichtigt die Person und abonniert sie, wie in einem
neuen Kommentar; eine Erwähnung, die du entfernst (oder ein Kommentar,
den du löschst), bevor ihre Mail verschickt ist, verschickt keine Mail.
Eine Mail, die noch nicht zugestellt werden konnte und auf einen neuen
Versuch wartet, geht nicht mehr raus, sobald jeder Kommentar darin
bearbeitet oder gelöscht ist.
Dasselbe gilt für Kommentare zu Mitteilungen, Dokumenten, Dateien und
Antworten auf Check-ins.

Zwischen den Kommentaren sagen leise Zeilen, was mit dem To-do passiert
ist, das Älteste zuerst, mit wer und wann (mit der Maus darüber die
genaue Zeit): erledigt und wieder geöffnet, in eine andere Liste oder
Gruppe verschoben, Personen zugewiesen oder entfernt, ein neuer Titel
oder eine neue Fälligkeit („hat die Daten … geändert“, sobald es einen
Beginn gibt), in den Papierkorb gelegt und wiederhergestellt. Die
Änderungen einer Person direkt nacheinander, innerhalb von zehn
Minuten, sind eine Zeile („hat das nach Erledigt verschoben und
erledigt“); Änderungen, die sich aufheben (erledigen und wieder öffnen,
dieselbe Person zuweisen und entfernen, eine Fälligkeit gesetzt und
entfernt), hinterlassen nichts, und von einem mehrmals geänderten Titel
oder einer mehrmals geänderten Fälligkeit wird die letzte gezeigt.
Kund:innen sehen die Zeilen aus der Zeit, in der das To-do für sie
sichtbar war, und „eine andere Liste“, wo sie den Namen einer Liste
nicht kennen dürfen. Änderungen an den Notizen stehen nicht da;
Mitarbeitende finden sie im Verlauf, im Menü „Mehr“ des To-dos.

Die Zeile, die sagt, dass jemand das To-do erledigt hat, nimmt eigene
Reaktionen an, getrennt von denen auf das To-do: Ein „🎉“ fürs
Erledigen sagt etwas anderes als ein „👍“ zum To-do. Nur die Person, die
es erledigt hat, wird benachrichtigt, in der Laterne. Wird das To-do später wieder geöffnet, bleiben die
Reaktionen auf dieser Zeile.

## Alte To-dos

To-dos, die niemand anrührt, bleiben nicht für immer. Ein offenes To-do
ist **veraltet**, wenn 90 Tage lang nichts damit passiert ist: keine
Änderung, kein Kommentar, kein Zuweisen, kein Verschieben (Reaktionen
zählen nicht). Änderungen seiner Liste oder seines Projekts zählen auch
nicht: die Liste verschieben, zusammenführen oder verbergen, jemand
verlässt das Projekt, auch wenn das Leute vom To-do nimmt. Ein
überfälliges To-do zählt ab seinem Fälligkeitsdatum, eines, das später
beginnt, ist vor seinem Beginn nicht veraltet.

Das Team, das einem veralteten To-do folgt, bekommt eine Mail („12 To-dos
werden als hinfällig markiert“), höchstens eine pro Tag; Kund:innen
nicht. Folgt ihm niemand aus dem Team, geht die Mail an das Team, das
seine Liste beobachtet, sonst an die Person, die die Liste erstellt hat,
sonst an das Team des Projekts, aber nicht an Personen, die das To-do
nicht mehr abonniert haben; abonniert wird es dabei nicht. Wer ein To-do nicht mehr
abonniert, findet es nicht mehr in der Mail, ebenso wer sie als
Beobachter:in der Liste bekommt und die Liste nicht mehr beobachtet. Ist es
archiviert oder im Papierkorb, wenn die Mail geht (auch seine Liste oder
sein Projekt), fehlt es ebenfalls, und ist es zurück und noch veraltet,
wird erneut gewarnt. Zwei Wochen später markiert Biwak es als hinfällig, ausser jemand
hat es offen gelassen: „Offen lassen“ in der Mail oder im Hinweis auf
der Seite des To-dos (nur das Team), oder irgendein Kommentar oder eine
Änderung. Wer
ihm folgt oder die Mail bekommen hat, hört davon; „Wieder öffnen“ holt
es zurück.

Eine Gruppe kann ihre To-dos stattdessen ein Jahr behalten, für einen
Backlog oder eine Liste von Ideen: „Unberührte To-dos ein Jahr behalten“
im Formular der Gruppe (nur das Team). Kopien der Liste und Projekte aus
einer Vorlage behalten das.

## Wiederholen

Wähle, wie oft es sich wiederholt: täglich, wöchentlich, monatlich oder
jährlich, mit einem Abstand, Wochentagen oder dem n-ten Wochentag im
Monat. Wenn du willst, setze „Wiederholt sich bis“ (nicht vor der
Fälligkeit) oder „Verbleibende Wiederholungen“. In Listen und auf der To-do-Seite zeigt ein
wiederkehrendes To-do ein Wiederholungssymbol; zeigst du darauf, steht
da, wie es sich wiederholt.

Ein wiederkehrendes To-do zu erledigen erstellt das nächste am Ende
derselben Liste und Gruppe, mit demselben Titel, denselben Notizen,
Zugewiesenen (auch deaktivierten) und Abonnent:innen und allen, die die
Liste beobachten, fällig am nächsten Datum der Regel nach
heute (oder nach der Fälligkeit, wenn du es früher erledigst). Ein
Beginn behält seinen Abstand: Beginnt es vier Tage vor der Fälligkeit,
tut es das nächste auch. Die Serie behält ihren Rhythmus: Verschiebst
du ein To-do von „alle drei Monate am 1.“ vom 1. Januar auf den
2. Februar, ist das nächste trotzdem am 1. April fällig, und
verschiebst du eines von „monatlich am 1.“ vom 1. Dezember auf den
25. November und erledigst es dann, ist das nächste am 1. Januar fällig;
die Wiederholung zu ändern zählt dann ab der Fälligkeit. Es gibt nie einen Stapel offener Kopien.
Kommentare bleiben beim erledigten To-do, die Dateien in seinen Notizen
stehen auch in denen des neuen, seine Checkliste beginnt mit lauter leeren Kästchen von vorn, und das neue verlinkt zurück („Vorheriges: …“). Die Wiederholung geht auf das neue
To-do über: Das erledigte wiederholt sich nicht mehr, sein Datum zu
ändern ändert also nichts anderes. Ein erledigtes To-do wieder zu
öffnen entfernt das nächste nicht. Das nächste in den Papierkorb zu
legen beendet die Serie: Das vorherige noch einmal zu erledigen erstellt
kein neues. Gibst du einem erledigten To-do wieder eine Wiederholung,
beginnt eine neue Serie.

## Die To-do-Seite

**To-dos** in der Leiste zeigt deine offenen To-dos über alle Projekte,
nach Projekt, Liste und Gruppe. Nach Fälligkeit gruppiert stehen sie in
Überfällig, Heute, Diese Woche (bis Sonntag), Nächste Woche, danach ein
Abschnitt pro Monat, und Kein Datum. Jedes Projekt hat dieselbe Seite
für seine eigenen To-dos. Erledigen geht an Ort und Stelle. Offene
To-dos, deren Beginn noch nicht gekommen ist, stehen am Ende unter
„Beginnt später“, das nächste zuerst.

Die Filter wirken, sobald du sie änderst:

- **Projekt** und **zugewiesen an**: über alle Projekte standardmässig
  deine eigenen, oder alle, niemand aktiv (niemand oder nur Personen,
  die nicht mehr dabei sind) oder eine Person (Kund:innen: ich, alle,
  niemand aktiv); die To-dos eines Projekts zeigen standardmässig die
  von allen und bieten die Personen an, denen seine To-dos zugewiesen
  sind. Ehemalige stehen unter „Inaktiv“, damit sich ihre offenen
  To-dos finden und übergeben lassen;
- **Team** (Mitarbeitende, wenn es Teams gibt): die To-dos, die
  mindestens einem seiner Mitglieder zugewiesen sind, auch über alle
  Projekte die von allen, ausser du wählst, an wen; mit „zugewiesen von:
  Ich“ die, die du einem von ihnen gegeben hast, oder, wenn du auch
  wählst, an wen, die, die du dieser Person gegeben hast und die auch
  jemandem aus dem Team zugewiesen sind;
- **zugewiesen von**: „Ich“ zeigt die To-dos, die du anderen gegeben
  hast, zugewiesen an irgendwen ausser dir, ausser du wählst, an wen
  (mit „Ich“ als zugewiesener Person die, die du dir selbst gegeben
  hast); eines, das du dir und jemand anderem gegeben hast, zählt auch,
  wobei „Warten auf andere“ auf dem Start deine eigenen weglässt;
- **Status**: „Erledigt“ zeigt erledigte To-dos, die neuesten zuerst,
  statt der Abschnitte;
- **Sichtbarkeit** (Mitarbeitende): für Kund:innen sichtbar oder
  intern;
- **gruppieren nach**: Projekt (der Standard) oder Fälligkeit.

„Mir zugewiesen“ oben (wenn jemand anderes gewählt ist) zeigt wieder
deine To-dos, mit den anderen Filtern. Dein Browser merkt sich die
Filter, ausser einen, der nicht mehr gilt (etwa ein Projekt, das es
nicht mehr gibt); „Filter zurücksetzen“ (da, wenn ein Filter gesetzt
ist) vergisst sie. To-dos archivierter Listen erscheinen hier nicht, die archivierter
Projekte und von Vorlagen nur auf der Seite ihres eigenen Projekts.

## Der Kalender

„Kalender“ in deinem Menü zeigt einen Link zu einem Kalender-Feed
(iCal) deiner offenen To-dos mit Fälligkeit, als ganztägige Termine (vom
Beginn bis zur Fälligkeit, wenn es einen Beginn gibt). Füge ihn in
deiner Kalender-App als Abonnement hinzu. Der Link braucht keine
Anmeldung, also behalte ihn für dich; „Neuen Link erstellen“ ersetzt
ihn, und der alte funktioniert nicht mehr. Der Feed zeigt nur, was du
sehen kannst.
