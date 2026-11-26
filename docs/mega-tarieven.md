# Mega-kwartierprijzen en Zendure-winst in Home Assistant

Met een dynamisch Mega-contract kun je de afnameprijs en terugleverwaarde per kwartier zien. Voeg de view uit `Dutch (NL) Integration/dashboard_mega_summary.yaml` toe aan je bestaande dashboard als je de twee prijzen naast elkaar wilt zien.

Voeg een app met `module: mega_tarieven` en `class: MegaTarieven` toe aan je lokale AppDaemon-configuratie. Stel de volgende velden in op basis van je eigen tariefblad en prijsbron.

- `spot_entity` is de kale Nederlandse beursprijs in EUR/kWh, met kwartieren in `raw_today` en `raw_tomorrow`.
- `contract_start` is de ingangsdatum als tekst in de vorm `YYYY-MM-DD`.
- `afnameopslag`, `terugleveropslag`, `energiebelasting_2026` en `energiebelasting_2027` zijn bedragen in EUR/kWh exclusief btw. Vul een terugleverinhouding in als positief bedrag.

Zet `input_text.dynamisch_nordpool_sensor` en `zendure_kwartieradministratie.price_entity` op `sensor.mega_stroom_afnameprijs`. Geef de P1-kWh-entiteiten per richting op in de lijsten `p1_afname` en `p1_teruglevering` van `zendure_kwartieradministratie`. Voeg beide telwerken toe als je slimme meter een normaal- en daltarief registreert. Zendure waardeert ieder afgesloten kwartier op basis van de netafname en teruglevering met en zonder batterij.

Voor het Energy Dashboard kun je `sensor.mega_stroom_afnameprijs` en `sensor.mega_stroom_terugleverprijs` selecteren. Die tweede sensor geeft de vergoeding buiten de saldering. De prognose in `sensor.mega_stroom_terugleverwaarde` houdt tot eind 2026 rekening met energiebelasting en btw binnen de salderingsgrens. Controleer de verwerking op je eigen jaarafrekening.
