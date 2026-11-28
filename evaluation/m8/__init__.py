"""PlantGuard M8 final evaluation: dataset handling, the offline harness, scoring and reports.

Three parts that are kept apart on purpose (docs/m8_evaluation_design.md):

- ``dataset``  loads and validates the scenario file and splits every case into the **system view** (the request
  text and the name of an injected failure) and the **evaluator view** (everything else).
- ``harness``  runs the system view through the M8 front door and the existing M6 team workflow, offline, and returns
  an observation. It never receives an evaluator view.
- ``scoring``  compares an observation with an evaluator view, one dimension at a time. It never calls the system.

``report`` writes the JSON and Markdown results. Repository tooling: not part of the installed package.
"""
