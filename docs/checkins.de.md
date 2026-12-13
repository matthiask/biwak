# Check-ins

Ein Check-in stellt gewählten Personen regelmässig dieselbe Frage („Woran
arbeitest du diese Woche?“) und sammelt die Antworten an einem Ort.
Meist ist er für das eigene Team.

## Einen einrichten

Mitarbeitende öffnen **Check-ins** auf der Seite des Projekts und wählen
„Neuer Check-in“:

- **Frage**: der Text, den die Personen sehen.
- **Gefragt**: wie oft (täglich, wöchentlich, monatlich, jährlich, mit
  einem Abstand und Wochentagen), **Zum ersten Mal gefragt am**
  (höchstens ein Jahr zurück, höchstens 20 Jahre voraus) und **Uhrzeit**, in der Zeitzone der
  Installation. 09:00 bleibt 09:00 auf
  der Uhr an der Wand, auch über die Umstellungen auf und von der
  Sommerzeit.
- **Für Kund:innen sichtbar**: Nur dann können Kund:innen gefragt
  werden und die Antworten sehen ([Kund:innen](clients.de.md)).
- **Gefragte Personen**: wer die Frage bekommt. Tippe einen Namen oder
  den eines Teams, um seine Mitglieder auf einmal hinzuzufügen;
  Kund:innen werden nur angeboten, solange „Für Kund:innen sichtbar“
  angehakt ist. Deaktivierte Personen und Personen, die die Frage nicht
  mehr sehen (sie haben das Projekt verlassen, oder Kund:innen, sobald
  sie intern ist), bleiben in der Liste, bis du sie entfernst, werden
  aber nicht gefragt und können nicht hinzugefügt werden. Die Seite der
  Frage markiert sie mit „(inaktiv)“ oder „(nicht gefragt: sieht den
  Check-in nicht)“; sind sie zurück, werden sie wieder gefragt.
  Die Aktivität sagt, wer hinzugekommen ist und wer entfernt wurde; nur
  sie werden benachrichtigt, nicht die Abonnent:innen der Frage.

„Pausieren“ hält das Fragen an, und „Fortsetzen“ beginnt es wieder;
Daten, die während der Pause verpasst wurden, werden nicht nachgeholt.
Pausieren und Fortsetzen benachrichtigen niemanden; die Aktivität zeigt
sie.
Pausierte Fragen (zum Beispiel nach einem Import) lassen sich auf der
Check-in-Seite des Projekts zusammen fortsetzen mit „Alle pausierten
fortsetzen“.

Mitarbeitende verschieben einen Check-in mit „In ein anderes Projekt
verschieben…“ in seinem Menü „Mehr“, mit seinen Runden und
Antworten. Gefragte Mitarbeitende, die nicht im anderen Projekt sind,
kommen dazu, wie zugewiesene Mitarbeitende, wenn eine Liste verschoben
wird; Kund:innen und Abonnent:innen, die ihn dort nicht sehen, werden
dort nicht gefragt und nicht mehr benachrichtigt (der Dialog nennt sie
vorher). Gefragte, die ihn nicht mehr sehen (sie haben das Projekt
verlassen), kommen nirgends dazu.

## Antworten

Wenn die Frage fällig ist, bekommen alle Gefragten eine Mail mit einem
Link zum Antwortformular und Links zur Frage oben und unten („Diese
Check-in-Frage öffnen“). Alle, die die Frage sehen können, dürfen auch
antworten, gefragt oder nicht („Antworten“ auf der Seite der Frage).
Öffne den Link, schreibe deine Antwort (Markdown, mit Erwähnungen und
Anhängen) und „Antwort speichern“. Steht in der Mail „Antworte auf diese
Mail, um zu antworten.“, antwortest du auch, indem du auf die Mail
antwortest. Antwortest du nochmals, änderst du deine Antwort: Hast du
geantwortet, heisst der Knopf auf der Seite „Antwort bearbeiten“. Eine
pausierte Frage bietet oben kein „Antworten“ an, eine fortgesetzte erst
wieder, wenn sie das nächste Mal gestellt wird: Was vor der Pause
gefragt wurde, wartet nicht mehr auf eine Antwort, sobald die Pause ein
Datum übersprungen hat, an dem gefragt worden wäre. Ebenso, wenn eine
Frage aus dem Papierkorb wiederhergestellt oder die Archivierung ihres
Projekts aufgehoben wird. Spät antworten kannst
du trotzdem, über den Link in der Mail. Mitarbeitende
holen ihre Antwort aus dem Papierkorb zurück, indem sie nochmals antworten;
zeigt das Kund:innen, was sie nicht sahen (Kommentare von der Zeit, als
die Frage intern war), sagt es das Formular vorher, und eine Antwort per
Mail wird nicht gepostet. Kund:innen, deren Antwort im Papierkorb ist,
antworten neu; Mitarbeitende können die alte weiterhin aus dem
Papierkorb wiederherstellen. Dann stehen beide da, jede mit ihrem eigenen
„Bearbeiten“; antwortest du nochmals, änderst du die neuere. Ein
Formular, das offen blieb, während deine Antwort in den Papierkorb kam,
speichert deinen Text genauso. Ein Formular, das du geöffnet hast,
bevor du anderswo (etwa per Mail) geantwortet hast, speichert nicht über
diese Antwort: Es sagt es und behält deinen Text. Ein
Check-in, der auf dich wartet, steht auf dem Start und auf der Seite des
Projekts.

Es gibt keine Erinnerungen: Die Mail ist das einzige Mal, dass du
gefragt wirst. Wer noch nicht geantwortet hat, steht auf der Seite der
Frage. Runden aus Basecamp nennen niemanden, und „Antworten“ (auf der
Seite, im CLI) beantwortet die letzte Runde, die Biwak gefragt hat (oben
auf der Seite); eine ältere oder importierte Runde beantwortest du mit
ihrem eigenen „Antworten“ neben ihrem Datum. Wer abwesend ist (siehe
[Benachrichtigungen](notifications.de.md)), wird dieses Mal nicht
gefragt und fehlt nicht.

## Die Antworten lesen

Die Seite der Frage zeigt die Antworten der letzten Runde, die neuesten
zuerst, mit wer noch nicht geantwortet hat, und ältere Runden darunter
(„Ältere anzeigen“). Jede Antwort hat Kommentare und Reaktionen. Der
Name einer Person führt zu allem, was sie über die Zeit geantwortet
hat.

## Mails zu Antworten

Die **Abonnent:innen** der Frage hören von den Antworten; anfangs sind
das die Gefragten und wer die Frage erstellt hat. Wie bei jedem Eintrag
ändern „Abonnieren“ und „Nicht mehr abonnieren“ auf der Seite der Frage
das, und „Verwalten…“ fügt weitere hinzu; solange es genau die
gefragten Personen sind, sagt die Seite „Dieselben wie die gefragten
Personen.“, statt sie nochmals aufzuzählen. Deine
Benachrichtigungsstufe spielt hier keine Rolle: Abonniert heisst, du
hörst von den Antworten. Antworten abonniert dich für deine eigene
Antwort (Kommentare dazu erreichen dich), nicht für die aller.
Gefragte, die die Frage eine Weile nicht sehen, abonnieren sie wieder,
sobald sie sie sehen (zurück im Projekt, das Projekt wieder für alle
Mitarbeitenden offen, die Frage wieder für Kund:innen sichtbar); wer später zu „Gefragte Personen“ hinzukommt, abonniert
sie nicht.

Alle Abonnent:innen wählen auf der Seite der Frage, wie sie von
Antworten hören („Mails zu Antworten“):

- **eine Zusammenfassung am nächsten Morgen** (der Standard): eine Mail
  um 07:00 mit allen Antworten dieser Runde (während du abwesend bist
  oder in deinen Ruhezeiten, wartet sie, und was gewartet hat, kommt als
  eine Mail pro Frage; sie kommt nicht, wenn du inzwischen etwas anderes
  gewählt oder nicht mehr abonniert hast; wählst du eine Mail pro
  Antwort, kommen die Antworten, die sie gehabt hätte, als ihre Mails,
  auch die einer Zusammenfassung, die noch nicht verschickt werden
  konnte);
- **eine Mail pro Antwort** (eine noch nicht verschickte kommt nicht,
  wenn du inzwischen etwas anderes gewählt hast, ausser sie erwähnt
  dich oder die Antwort kam nach der Zusammenfassung der Runde);
- **keine Mails**.

Solange eine Frage im Papierkorb ist, oder alle Antworten einer Runde,
wartet ihre Zusammenfassung; wiederhergestellt, geht sie hinaus.

„Nicht mehr abonnieren“ in der Mail der Frage oder der Zusammenfassung
beendet die Zusammenfassungen, oder die Mails zu jeder Antwort, wenn du
die gewählt hast. Wirst du gefragt, wirst du weiterhin
gefragt und bekommst die Mail der Frage; Mitarbeitende können dich aus
„Gefragte Personen“ entfernen.

Mit „Keine Mails“ in deinen Einstellungen bekommst du gar keine
Check-in-Mails, weder die Fragen noch die Antworten; die Check-ins, die
auf dich warten, stehen auf dem Start.
