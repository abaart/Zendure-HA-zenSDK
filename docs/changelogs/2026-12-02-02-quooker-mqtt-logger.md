---
title: "Elk bericht van de Quooker-stekker in VictoriaMetrics"
summary: "Een nieuwe AppDaemon-app legt elk Zigbee2MQTT-bericht van de Quooker-stekker vast, met spanning, stroom, vermogen en energie op één tijdstempel."
---

## Meetdata

De HA Recorder en de InfluxDB-koppeling bewaren per sensor alleen een nieuwe waarde. Blijft de stroom of spanning gelijk, dan ontbreekt het bericht. Spanning, stroom en vermogen krijgen daardoor elk een eigen tijdstempel. Voor de analyse van de weerstand van het Quooker-element moeten ze juist bij elkaar horen.

De app `quooker_mqtt_logger` luistert direct naar `zigbee2mqtt/Quooker powermeter`. Elk bericht wordt één regel in VictoriaMetrics: `z2m_quooker_voltage`, `_current`, `_power`, `_energy`, `_linkquality` en `_state`, met label `db="z2m_logger"`. Alle waarden van één bericht delen de tijdstempel van ontvangst in AppDaemon, op de milliseconde.

Valt VictoriaMetrics weg, bijvoorbeeld bij het uurlijkse snapshot, dan houdt de app de berichten vast en stuurt ze daarna in volgorde na. Bij een herstart van AppDaemon gaan onverzonden berichten via een bestand in `/share/quooker_mqtt_logger/` mee naar de volgende start. Een vol geraakte buffer en een gat in de berichtenstroom staan in het AppDaemon-log. Het wachtwoord van VictoriaMetrics komt uit de HA-secrets.

`scripts/deploy_ha.sh` neemt de nieuwe app mee.
