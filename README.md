# SNEmbedded

## Tools

- [AI Compare Studio](AICompareStudio/README.md): a file comparison tool with an AI agent for ARXML, C/C++, Excel, Word, PDF and note files. It writes an HTML difference report.
- [ProAnaly](ProAnaly/README.md): a static analyzer for embedded and automotive C projects. It maps every variable, function and macro and who reads and writes them, measures memory per file and function (including worst-case stack), runs 80 safety checks (out-of-bounds access within and across functions, NULL and use-after-free, loop counter overflow, ISR and multicore data races, timing, AUTOSAR ARXML mismatches, untrusted CAN/diagnostic input, ASIL freedom from interference, CAN DBC and SVD register mismatches, error handling, HIS metrics, requirements traceability, a MISRA C:2012 subset with a compliance summary), shows change impact between versions, generates unit test skeletons with fixes mapped to MISRA C, CERT C and ISO 26262, compares against baselines in CI, and shows it all in a desktop app, an HTML report and a PDF.
- [MagicAgents](MagicAgents/README.md): design and plan for a multi-agent AI assistant that finds, validates and answers engineering tasks by requirement ID across Git, codebeamer, PTC, Enterprise Architect and SharePoint, with a safety review step.
- [Magna HMI HIL Simulator](HMISimulator/README.md): a hardware-in-the-loop HMI simulator for Linux and Windows. It simulates driver inputs and vehicle signals and sends them over Ethernet to NVIDIA Thor or another ECU. Parts: C++ engine, C target library, TypeScript web panel, C# Windows app, Java SDK.
- [NetraCarModels](NetraCarModels/README.md): NetraInno HyperDrive, ten original procedural 3D concept cars (city car to hypercar) with a browser viewer and ready-made glTF (.glb) files.
