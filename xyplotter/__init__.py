"""
xyplotter — a framework for XY-plotter test-stand applications.

  plotter      XYPlotter: the parent class of every application (test
               lifecycle, selector, acquisition, logging); Selection,
               Dropdown, the Hardware protocol.
  window       PlotWindow: the live XY plot window an XYPlotter owns (two Y
               axes, indicator cards, Start, dock pane button);
               PlotSpec/AxisSpec describe it.
  daq          AnalogInput (NI-DAQmx) and simulation-file helpers.
  datalog      Raw XY logs (DataLogger) and long-format results.csv (ResultsLog).
  config       Strict YAML config loading into an app's config classes.
  dock_pane    The foldable pane at the main window's right, one tab per page.
  chart_page   Pane page: info lines and a small chart.
  config_page  Pane page: config.yaml editor.

Applications live under apps/ (e.g. apps/flowgrind).
"""
