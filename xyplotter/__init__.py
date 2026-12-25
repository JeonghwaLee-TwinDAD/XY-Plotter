"""
xyplotter — a framework for XY-plotter test-stand applications.

  plotter      XYPlotter: the live XY plot window (two Y axes, indicator
               cards, Start, settings button); PlotSpec/AxisSpec describe it.
  program      TestProgram: the test orchestrator and lifecycle an app
               subclasses; Selection, CycleButton, the Hardware protocol.
  daq          AnalogInput (NI-DAQmx) and simulation-file helpers.
  datalog      Raw XY logs (DataLogger) and long-format results.csv (ResultsLog).
  config       Strict YAML config loading against an app's schema.
  settings_ui  Settings menu, config.yaml editor and docked chart windows.

Applications live under apps/ (e.g. apps/flowgrind).
"""
