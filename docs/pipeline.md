# Graphe du pipeline AutoDev

Genere automatiquement depuis `src/agent_orchestrateur/graphe.py` : ne pas modifier a la main,
relancer `make graphe` apres toute modification du graphe.

- trait plein : enchainement inconditionnel
- pointilles : decision du routage (`ok` / `corriger` / `abandon` / `continuer`)

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	po(po)
	architect(architect)
	test_agent(test_agent)
	developer(developer)
	qa_backend(qa_backend)
	correction_backend(correction_backend)
	revision_tests(revision_tests)
	frontend(frontend)
	qa_frontend(qa_frontend)
	correction_frontend(correction_frontend)
	dockerization(dockerization)
	validation_docker(validation_docker)
	correction_docker(correction_docker)
	securite(securite)
	correction_securite(correction_securite)
	decision_securite(decision_securite<hr/><small><em>__interrupt = before</em></small>)
	generation_e2e(generation_e2e)
	e2e(e2e)
	correction_e2e(correction_e2e)
	echec(echec)
	approbation(approbation<hr/><small><em>__interrupt = before</em></small>)
	__end__([<p>__end__</p>]):::last
	__start__ --> po;
	approbation -.-> architect;
	approbation -.-> po;
	architect -. &nbsp;abandon&nbsp; .-> echec;
	architect -. &nbsp;continuer&nbsp; .-> test_agent;
	correction_backend -. &nbsp;abandon&nbsp; .-> echec;
	correction_backend -. &nbsp;continuer&nbsp; .-> qa_backend;
	correction_docker -. &nbsp;abandon&nbsp; .-> echec;
	correction_docker -. &nbsp;continuer&nbsp; .-> validation_docker;
	correction_e2e -. &nbsp;continuer&nbsp; .-> e2e;
	correction_e2e -. &nbsp;abandon&nbsp; .-> echec;
	correction_frontend -. &nbsp;abandon&nbsp; .-> echec;
	correction_frontend -. &nbsp;continuer&nbsp; .-> qa_frontend;
	correction_securite -. &nbsp;abandon&nbsp; .-> echec;
	correction_securite -. &nbsp;continuer&nbsp; .-> securite;
	decision_securite -. &nbsp;corriger&nbsp; .-> correction_securite;
	decision_securite -. &nbsp;abandon&nbsp; .-> echec;
	decision_securite -. &nbsp;ok&nbsp; .-> generation_e2e;
	developer -. &nbsp;abandon&nbsp; .-> echec;
	developer -. &nbsp;continuer&nbsp; .-> qa_backend;
	dockerization -. &nbsp;abandon&nbsp; .-> echec;
	dockerization -. &nbsp;continuer&nbsp; .-> validation_docker;
	e2e -. &nbsp;fin&nbsp; .-> __end__;
	e2e -. &nbsp;corriger&nbsp; .-> correction_e2e;
	e2e -. &nbsp;abandon&nbsp; .-> echec;
	frontend -. &nbsp;abandon&nbsp; .-> echec;
	frontend -. &nbsp;continuer&nbsp; .-> qa_frontend;
	generation_e2e -. &nbsp;continuer&nbsp; .-> e2e;
	generation_e2e -. &nbsp;abandon&nbsp; .-> echec;
	po -.-> approbation;
	po -. &nbsp;continuer&nbsp; .-> architect;
	po -. &nbsp;abandon&nbsp; .-> echec;
	qa_backend -. &nbsp;corriger&nbsp; .-> correction_backend;
	qa_backend -. &nbsp;abandon&nbsp; .-> echec;
	qa_backend -. &nbsp;ok&nbsp; .-> frontend;
	qa_backend -. &nbsp;reviser_tests&nbsp; .-> revision_tests;
	qa_frontend -. &nbsp;corriger&nbsp; .-> correction_frontend;
	qa_frontend -. &nbsp;ok&nbsp; .-> dockerization;
	qa_frontend -. &nbsp;abandon&nbsp; .-> echec;
	revision_tests -. &nbsp;abandon&nbsp; .-> echec;
	revision_tests -. &nbsp;continuer&nbsp; .-> qa_backend;
	securite -. &nbsp;corriger&nbsp; .-> correction_securite;
	securite -. &nbsp;decider&nbsp; .-> decision_securite;
	securite -. &nbsp;abandon&nbsp; .-> echec;
	securite -. &nbsp;ok&nbsp; .-> generation_e2e;
	test_agent -. &nbsp;continuer&nbsp; .-> developer;
	test_agent -. &nbsp;abandon&nbsp; .-> echec;
	validation_docker -. &nbsp;corriger&nbsp; .-> correction_docker;
	validation_docker -. &nbsp;abandon&nbsp; .-> echec;
	validation_docker -. &nbsp;ok&nbsp; .-> securite;
	echec --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```
