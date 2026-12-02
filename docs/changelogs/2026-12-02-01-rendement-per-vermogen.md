---
title: "Rendement per vermogen in de batterijstrategie"
summary: "De strategie rekent bij laag vermogen met het gemeten hogere omzettingsverlies en plant daardoor minder handel op 100 W."
---

## Batterijstrategie

Elke actieve SolarFlow 800 Plus verliest bij laden en ontladen een vrijwel vast vermogen van ongeveer 14 W. Bij 100 W kost omzetten daardoor 10 tot 13 procentpunt meer dan bij vol vermogen. De strategie rekent nu per vermogensopdracht met dat verlies. Daarbij telt de strategie hoeveel units de proxy voor die opdracht inzet.

Bij vol vermogen per unit blijft het rendement gelijk aan het gemeten 24-uursgemiddelde. Handel met een kleine marge op laag vermogen valt weg. Een voorraad gaat bij voorkeur in minder kwartieren op hoger vermogen het net op.

De waarden komen uit één meting aan één unit bij ongeveer 18 °C. In `apps.yaml` kun je het vaste verlies aanpassen; met 0 W rekent de strategie weer met het oude constante rendement. Het sensorattribuut `rendement_per_vermogen` toont de gebruikte curve.
