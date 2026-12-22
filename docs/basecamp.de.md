# Von Basecamp her

Biwak hat von Basecamp gelernt: Projekte mit To-do-Listen, Mitteilungen,
Dokumente und Dateien, Check-ins, Kund:innen, die nur sehen, was ihnen
gezeigt wird, und Mails, auf die du antworten kannst. Das meiste, was du
kennst, funktioniert gleich. Diese Seite zeigt, wo Biwak anders ist und
warum, damit dich nichts überrascht.

## Gleich wie in Basecamp

Benachrichtigungen in der App (die Laterne), die nicht mehr gemailt
werden, wenn du sie gelesen hast, Ruhezeiten und Abwesenheit,
Reaktionen, das Abzeichen und der Reiter an dem, was Kund:innen sehen,
keine internen Kommentare zu dem, was Kund:innen sehen, live gemeinsam
geschriebene Dokumente, To-dos aus einer hineingezogenen Datei,
Startdaten, Teams und öffentliche Links funktionieren weitgehend, wie du
sie kennst.

## Weniger Orte zum Suchen

- **Eine Art Liste.** Neben den To-do-Listen gibt es kein Kartenboard:
  Jede Liste lässt sich als Board zeigen, ihre Gruppen als Spalten
  ([To-dos](todos.de.md)). Ein To-do bleibt in beiden Ansichten
  dasselbe.
- **Kein Chat, keine Pings, kein Terminplan.** Gespräche bleiben beim
  To-do oder bei der Mitteilung, um die es geht, wo du sie wiederfindest.
  Fälligkeiten stehen an den To-dos; die To-do-Seite listet sie nach
  Datum, und deine eigenen kannst du in deine Kalender-App holen.
- **Keine Kommentare zu Listen und Ordnern.** Ein Kommentar zu einer
  Liste wird zu einem eigenen To-do, das niemand abhaken kann.
  Kommentiere die To-dos, oder schreibe eine Mitteilung.
- **Nur Projekte und Listen werden archiviert.** To-dos werden
  erledigt, alles andere kommt in den Papierkorb, wenn es nicht mehr
  gebraucht wird.

## Von weniger hören

- **Neue Mitglieder werden nicht überflutet.** Wer einem Projekt
  beitritt, abonniert nichts, was schon da ist; du hörst von dem, was ab
  jetzt passiert.
- **„Nur was mich betrifft“ ist die Standardstufe:** Du hörst davon,
  wenn du erwähnt oder zugewiesen wirst, und von deinen eigenen Sachen.
  „Alles“ ist eine Wahl, pro Person oder pro Projekt
  ([Benachrichtigungen](notifications.de.md)).
- **Eine Benachrichtigung pro Änderung.** In derselben Änderung
  zugewiesen und erwähnt ergibt eine Benachrichtigung, nicht zwei.

## Kund:innen

- **Den Schalter gibt es nur zuoberst:** an Listen, Ordnern, Check-ins
  und an Mitteilungen, Dokumenten und Dateien ausserhalb von Ordnern.
  Was darin ist, folgt seiner Liste oder seinem Ordner und hat keinen
  eigenen Schalter. Das zählt vor allem bei Dateien: Ein Ordner, der
  Kund:innen gezeigt wird, zeigt alles darin, Unterordner inbegriffen,
  und eine Datei, die in einen internen Ordner verschoben wird, ist
  verborgen ([Kund:innen](clients.de.md)).
- **Zeigen fragt zuerst** und sagt, was sich ändert. Verbergen ist ein
  Klick.

## Schreiben

- **Checklisten in jedem Text.** Notizen, Kommentare, Mitteilungen und
  Dokumente können Checklisten haben (`- [ ]`), direkt auf der Seite
  abgehakt und auf der Zeile des To-dos gezählt.
- **API und CLI geben Texte als Markdown zurück.**
- **To-dos aus Text hinzufügen** legt alles in die Liste, auf die du ihn
  ziehst: Überschriften werden Gruppen, nicht neue Listen.
- **Links auf Basecamp** in Texten führen zum importierten To-do, zur
  Liste (der Link einer Gruppe oder Spalte zur Gruppe auf ihrer Liste),
  zur Mitteilung, Datei, Check-in-Antwort, zum Kommentar oder zur Antwort
  auf eine weitergeleitete Mail, sobald es in Biwak ist und du
  es sehen kannst, auch später eingefügte Links; sonst führen sie zu
  Basecamp.

## Sich bewegen

- **Die Befehlspalette** (<kbd>Ctrl</kbd>+<kbd>K</kbd> oder
  <kbd>/</kbd>) springt zu Projekten, Personen und Einträgen und führt
  Aktionen der Seite aus; einzelne Tasten wirken innerhalb der Seiten
  und lassen sich abschalten ([Tastatur](keyboard.de.md)).
- **Öffentliche Links laufen ab**, nach 1 bis 30 Tagen, und der Dialog
  bietet zuerst den eigenen Link des Eintrags an: Wer ein Konto hat,
  braucht nie einen öffentlichen.
- **Wenn jemand nicht mehr dabei ist**, bleiben die Zuweisungen, so
  lassen sich die offenen To-dos noch finden und übergeben, mehrere auf
  einmal.

## Anmelden und der Rest

- **Keine Passwörter.** Du meldest dich mit einem Code per Mail, einem
  Passkey oder mit Google oder Microsoft an, wie es deine Organisation
  erlaubt ([Anmelden](sign-in.de.md)).
- **Biwak läuft auf dem eigenen Server deiner Organisation**, auf
  Deutsch und Englisch, gewählt pro Person.
- **Basecamp-Projekte lassen sich importieren**, durch Admins, mit
  ihren Personen, Kommentaren und Dateien. Personen bekommen die
  Organisation ihrer Firma in Basecamp (eine Firma mit Kund:innen wird
  eine Organisation von Kund:innen, ihre Externen bekommen keine),
  ohne Firma die Organisation der Domain ihrer Adresse. Erneut importiert übernimmt ein Projekt, was sich
  in Basecamp seither geändert hat, auch Verschobenes (eine Gruppe mit
  ihren To-dos in eine andere Liste; zwei Ordner, die du umgekehrt
  ineinander verschoben hast als Basecamp, kommen so, wie sie in
  Basecamp sind); was du selbst verschoben hast (To-dos, Karten,
  Dokumente, Dateien, Ordner), bleibt, wo du es hingetan hast, ausser
  Basecamp hat es auch verschoben, oder es ist in Basecamp intern und
  Kund:innen würden es sehen; ein To-do, das du von einer hier deaktivierten Person übergeben
  hast, bleibt bei der neuen Person; was du in Biwak an etwas geändert
  hast, das in Basecamp gleich geblieben ist, bleibt, ebenso Name,
  Beschreibung und Zugang eines Projekts, wo Basecamp genau das nicht
  geändert hat, und ob Kund:innen eine Liste, einen Ordner oder ein
  Check-in sehen, ausser Basecamp hat genau das umgeschaltet (eine
  Mitteilung, ein Dokument oder eine Datei, die sich in Basecamp
  geändert hat, bekommt den Schalter aus Basecamp, aber nicht ein Dokument
  oder eine Datei, die du aus dem Ordner nach zuoberst oder in einen
  Ordner verschoben hast; der Bericht des
  Imports nennt, was du intern gemacht hast und Kund:innen wieder
  sehen). Was in Basecamp in
  den Papierkorb kam, kommt auch hier in den Papierkorb (bei einer
  Gruppe oder einer Spalte eines Kartenboards ihre To-dos, nicht die, die
  du hineinverschoben hast: Gruppen haben keinen Papierkorb, der Bericht
  des Imports nennt sie; ein Kommentar
  bleibt und steht im Bericht); was Basecamp
  aus einer Liste oder einem Ordner in Biwaks Papierkorb verschoben hat,
  kommt aus dem Papierkorb zurück, ausser du hast es einzeln in den
  Papierkorb gelegt; was hier
  gelöscht wurde, wird nicht wieder importiert. Was in einer Liste
  oder einem Ordner, die Kund:innen sehen, intern war, kommt in eine
  interne Liste oder einen internen Ordner daneben, „… (internal)“, auch
  wenn Basecamp die Liste oder den Ordner später Kund:innen zeigt (nicht,
  was du hinausverschoben hast), oder wenn Basecamp es in eine interne
  Liste oder einen internen Ordner (oder intern zuoberst) verschiebt, während du seine Liste
  oder seinen Ordner in ein anderes Projekt verschoben hast (dort); sie
  kommen mit ihrer Liste oder ihrem Ordner in den Papierkorb und zurück.
  Eine Liste, die du mit einer anderen zusammengeführt hast, bleibt
  zusammengeführt, auch während eines laufenden Imports: Spätere Importe
  (und der Rest des laufenden) bringen ihre To-dos, auch neue, in
  die Liste, in die sie zusammengeführt wurde; diese behält ihren Titel
  und ihre Sichtbarkeit. Mit ihrer Liste „… (internal)“ zusammengeführt,
  kommt alles dorthin und bleibt, wenn Basecamp die Liste in den
  Papierkorb legt; diese mit ihr zusammengeführt, kommen ihre internen
  To-dos in die Liste, die bleibt. Ihre Liste „… (internal)“, nicht
  zusammengeführt, kommt weiterhin mit der Liste in Basecamp in den
  Papierkorb und zurück, ausser sie ist in einem anderen Projekt als die
  Liste, in die sie zusammengeführt wurde. Aus dem Papierkorb wiederhergestellt und die
  andere Liste zurück in sie zusammengeführt, folgt die Liste wieder
  Basecamps Änderungen. Die Liste „… (internal)“ mit
  einer anderen Liste zusammengeführt, die Kund:innen sehen: Was in
  Basecamp intern ist, kommt in eine neue interne Liste daneben, „…
  (internal)“ mit deren Titel, oder in die Liste „… (internal)“, die
  jene schon aus Basecamp hat: eine Liste für beide.
  Ein Titel, der länger ist, als Biwak erlaubt (500 Zeichen, bei einer
  Gruppe 200), wird mit „…“ gekürzt; der ganze Titel steht zuoberst in
  den Notizen des To-dos, der Beschreibung der Liste oder dem Text der
  Mitteilung.
  Ein Check-in mit internen Antworten bleibt intern. Kund:innen, die ein
  Check-in beantwortet haben, werden gefragt, sobald sie aktiviert sind. Der Verlauf eines
  importierten Eintrags beginnt mit seinem Import („Erstellt“ durch den
  Basecamp-Import, zur Zeit des Imports) und den Zuweisungen, die er
  mitbrachte; was der Import gleich danach setzt (die Zeiten aus
  Basecamp, Erledigtes, die Sichtbarkeit), steht nicht da.

## Was Biwak nicht tut

- **Zeiterfassung und Rechnungen.** Nutze dafür deine bisherigen
  Werkzeuge; ein Projekt kann darauf verlinken (füge auf der Seite des
  Projekts einen Link hinzu).
- **Chat.** Diskutiert wird in Kommentaren zu To-dos und Mitteilungen.
- **Ein Projektkalender.** To-dos haben Fälligkeiten, und die To-do-Seite
  listet sie nach Datum; deine eigenen To-dos kannst du in einer
  Kalender-App abonnieren ([To-dos](todos.de.md)).
- **Hill Charts und Doors.** Verlinke die Werkzeuge, die ihr nutzt, auf
  der Seite des Projekts.
- **To-dos ausserhalb von Listen.** Jedes To-do gehört zu einer Liste.
