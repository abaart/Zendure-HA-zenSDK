# Kouderating SolarFlow 800 Plus

De drie SolarFlow 800 Plus-units hebben elk één ingebouwd pack van 1,92 kWh. De proxy rapporteert per unit 1.000 W laadvermogen en 800 W ontlaadvermogen. Die nominale waarden veranderen niet bij koude packs.

## Metingen uit Home Assistant

Voor de laadcurve koppelden we de vermogensopdracht per unit aan het gemeten AC-vermogen, de hoogste gemeten celtemperatuur van het pack en de SoC. Uit 20–30 november 2026 kwamen 275 vijfminutenvensters met een aanhoudende opdracht van minstens 950 W per unit en 20–70% SoC. Vensters uit hetzelfde laadblok zijn gecorreleerd.

| Packtemperatuur | Mediaan AC-laadvermogen per unit | Vensters |
| --- | ---: | ---: |
| 6–<8 °C | 364 W | 5 |
| 8–<10 °C | 545 W | 11 |
| 10–<12 °C | 626 W | 22 |
| 12–<14 °C | 642 W | 31 |
| 14–<16 °C | 785 W | 27 |
| 16–<18 °C | 822 W | 34 |
| 18–<20 °C | 907 W | 39 |
| 20–<21 °C | 955 W | 19 |
| 21–<22 °C | 969 W | 17 |
| ≥22 °C | 999 W | 70 |

- In vijf vensters op 29 november met een laadopdracht van circa 3 kW kwam bij 8–10 °C gemiddelde packtemperatuur ongeveer 1,59 kW binnen. In 25 vensters waarin het koudste pack minstens 20 °C was, kwam mediaan 2,99 kW binnen.
- Bij 2–6 °C waren er elf vijfminutenvensters met circa 600 W vraag die 357–362 W haalden. De schatting tussen 0 en 2 °C is een extrapolatie. Stroom voor de zelfverwarming en de opstartduur bij vorst zijn niet gekalibreerd.
- Tijdens 334 stabiele ontlaadvensters met minstens 750 W opdracht per unit was de packtemperatuur minstens 12 °C. Ook bij 12–14 °C lag de mediaan rond 799 W. Zeven kortere metingen bij 10–12 °C haalden 799–800 W. Er is te weinig bewijs voor een aparte ontlaadcurve bij lagere temperaturen.
- De uurstatistieken van 1 september tot en met 30 november bevatten 6.524 complete unit-uren. Een volledig uur met 950–1.050 W opdracht bij 20–70% SoC kwam elf keer voor, steeds bij 20 °C of warmer. In 14 koelere uren met minstens 750 W gemiddelde opdracht kwam gemiddeld 628–795 W binnen. De opdracht wisselde in die uren. De detailcurve komt daarom uit de ruwe novemberhistorie.
- De passieve packtemperatuur na een rustperiode is geschat uit 35 blokken van minimaal één uur, met onder 75 W gemeten AC-vermogen per unit. Een halveringstijd van 4,5 uur richting buiten +3,5 °C gaf 0,67 °C RMSE. Het bestaande thermische model met 7,5 uur richting de buitentemperatuur gaf 1,54 °C RMSE. Bij toetsing waarbij steeds één startdag buiten de fit bleef, was de RMSE 0,73 °C. Buienradar als onafhankelijke meetreeks gaf 0,98 °C RMSE voor 4,5 uur en +3,5 °C.

## Externe bevestiging

- Zendure specificeert voor de SolarFlow 800 Plus 1.000 W AC laden, 800 W AC ontladen en een laadtemperatuur vanaf 0 °C. Bij kou kan het BMS begrenzen. De verwarming kan netstroom gebruiken voordat er energie wordt opgeslagen. [Specificaties en FAQ](https://www.zendure.de/products/solarflow-800-plus), [Zendure over zelfverwarming](https://www.zendure.nl/blogs/news/thuisbatterij-laadt-niet-op-bij-kou#zelfverwarming-van-de-batterij-wanneer-ze-start-waar-de-energie-vandaan-komt-en-wat-ze-verbruikt)
- Een wintertest op hetzelfde model mat na een firmware-update ongeveer 370 W vanaf 3 °C, 800 W rond 14 °C en vol vermogen vanaf 21 °C. Een eigenaar van vier units mat bij 17–20 °C ongeveer 500–520 W per koud pack en 930–960 W vanaf 21 °C. De andere waarden in de eigen Recorder-data onderstrepen dat de precieze overgang per installatie en firmware verschilt. [Smartzone-wintertest](https://www.smartzone.de/zendure-solarflow-800-plus-test/#das-zendure-solarflow-800-plus-im-winterbetrieb), [Meting in Zendure-HA #1699](https://github.com/Zendure/Zendure-HA/issues/1699#issue-5779694408)

## Verwerking in de planning

`DynamischHandelen._verwerk_koude_laadlimieten()` berekent per prijsslot de passieve temperatuur per pack en voegt de laadlimieten toe voordat de drie plannen `los_dp_op()` aanroepen. Bij een onbekende packtemperatuur of een andere opstelling valt de planner terug op het bestaande model. De passieve projectie rekent geen toekomstige laadwarmte mee. Daardoor kan de werkelijke opname tijdens een langer laadblok sneller herstellen dan gepland. De temperatuurmeting bij de volgende berekening verwerkt die opwarming alsnog.

`los_dp_op()` beperkt de verwachte AC-opname voor iedere laadopdracht via de koudecurve en de bestaande SoC-derating. De proxy kan meer units activeren bij een hogere opdracht. Bij onbekende unitselectie rekent de planner met de koudste units die de proxy bij die opdracht kan selecteren. Voorheen kon de verwachte opname ook bij koude packs tot het nominale vermogen oplopen. `vermogen_w` blijft de opdracht en `verwacht_vermogen_w` is de energiegrondslag voor de planning en de kasstroom. `koude_laadlimiet_w` en `koudste_batterij_temp_c` tonen de fysieke aanname per slot. Het lopende kwartier behoudt zijn opdracht. De lagere verwachte opname telt mee in de voorraadprojectie naar de volgende kwartiergrens.
