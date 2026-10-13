# Sources

The passages in `sources.jsonl` are excerpts of the Wikipedia articles below, at the revisions listed,
used under the **Creative Commons Attribution-ShareAlike 4.0** licence
(https://creativecommons.org/licenses/by-sa/4.0/). They were split into passages and are otherwise
unchanged. The Working memory revision carries a vandalised sentence ("It was renamed the awareness buffer in
2026.") in `working-memory-3`, found on 14 Oct 2026. `sources.jsonl` keeps it, exactly as captured.
- Dataset v1 (`companion_*.jsonl`) includes it, but only in retrieved passages (49 training, 1 validation and 2 test
  conversations), never in a target reply.
- Dataset v2 (`companion2_*.jsonl`) removes it as it loads the passages (`REDACTIONS` in
  `tools/finetune/build_companion_dataset_v2.py`).

The datasets built from these passages are shared under the same licence.

| Article | Revision | Passages |
|---|---|---|
| [Photosynthesis](https://en.wikipedia.org/w/index.php?title=Photosynthesis&oldid=1379238357) | 1379238357 | 6 |
| [Cellular respiration](https://en.wikipedia.org/w/index.php?title=Cellular_respiration&oldid=1370896130) | 1370896130 | 6 |
| [DNA replication](https://en.wikipedia.org/w/index.php?title=DNA_replication&oldid=1376313272) | 1376313272 | 6 |
| [Natural selection](https://en.wikipedia.org/w/index.php?title=Natural_selection&oldid=1373147121) | 1373147121 | 6 |
| [Mitosis](https://en.wikipedia.org/w/index.php?title=Mitosis&oldid=1371936568) | 1371936568 | 6 |
| [Newton's laws of motion](https://en.wikipedia.org/w/index.php?title=Newton%27s_laws_of_motion&oldid=1375948061) | 1375948061 | 6 |
| [Laws of thermodynamics](https://en.wikipedia.org/w/index.php?title=Laws_of_thermodynamics&oldid=1379152364) | 1379152364 | 6 |
| [Electric current](https://en.wikipedia.org/w/index.php?title=Electric_current&oldid=1377022940) | 1377022940 | 6 |
| [Plate tectonics](https://en.wikipedia.org/w/index.php?title=Plate_tectonics&oldid=1376119468) | 1376119468 | 6 |
| [Water cycle](https://en.wikipedia.org/w/index.php?title=Water_cycle&oldid=1368240581) | 1368240581 | 6 |
| [Supply and demand](https://en.wikipedia.org/w/index.php?title=Supply_and_demand&oldid=1378800284) | 1378800284 | 6 |
| [Inflation](https://en.wikipedia.org/w/index.php?title=Inflation&oldid=1379124455) | 1379124455 | 6 |
| [Opportunity cost](https://en.wikipedia.org/w/index.php?title=Opportunity_cost&oldid=1369366993) | 1369366993 | 6 |
| [Comparative advantage](https://en.wikipedia.org/w/index.php?title=Comparative_advantage&oldid=1374854252) | 1374854252 | 6 |
| [Machine learning](https://en.wikipedia.org/w/index.php?title=Machine_learning&oldid=1378799175) | 1378799175 | 6 |
| [Gradient descent](https://en.wikipedia.org/w/index.php?title=Gradient_descent&oldid=1373673523) | 1373673523 | 6 |
| [Overfitting](https://en.wikipedia.org/w/index.php?title=Overfitting&oldid=1374396766) | 1374396766 | 6 |
| [Database normalization](https://en.wikipedia.org/w/index.php?title=Database_normalization&oldid=1361644936) | 1361644936 | 5 |
| [Domain Name System](https://en.wikipedia.org/w/index.php?title=Domain_Name_System&oldid=1376778695) | 1376778695 | 6 |
| [Transmission Control Protocol](https://en.wikipedia.org/w/index.php?title=Transmission_Control_Protocol&oldid=1379364197) | 1379364197 | 6 |
| [Public-key cryptography](https://en.wikipedia.org/w/index.php?title=Public-key_cryptography&oldid=1379508921) | 1379508921 | 6 |
| [Cryptographic hash function](https://en.wikipedia.org/w/index.php?title=Cryptographic_hash_function&oldid=1376147393) | 1376147393 | 6 |
| [Big O notation](https://en.wikipedia.org/w/index.php?title=Big_O_notation&oldid=1375605201) | 1375605201 | 3 |
| [Binary search](https://en.wikipedia.org/w/index.php?title=Binary_search&oldid=1376409833) | 1376409833 | 6 |
| [Virtual memory](https://en.wikipedia.org/w/index.php?title=Virtual_memory&oldid=1379030801) | 1379030801 | 6 |
| [Cognitive load](https://en.wikipedia.org/w/index.php?title=Cognitive_load&oldid=1379873848) | 1379873848 | 6 |
| [Spaced repetition](https://en.wikipedia.org/w/index.php?title=Spaced_repetition&oldid=1378842130) | 1378842130 | 6 |
| [Bloom's taxonomy](https://en.wikipedia.org/w/index.php?title=Bloom%27s_taxonomy&oldid=1375527571) | 1375527571 | 4 |
| [Working memory](https://en.wikipedia.org/w/index.php?title=Working_memory&oldid=1378823298) | 1378823298 | 6 |
| [Scientific method](https://en.wikipedia.org/w/index.php?title=Scientific_method&oldid=1376633181) | 1376633181 | 6 |
