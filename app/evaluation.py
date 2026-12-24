"""Evaluation page. It has no numbers until phase 5 writes real results."""
from components import states

states.header("Evaluation", "How well AskDB does on verified test questions.")
states.message(":blue[:material/bar_chart:]", "No evaluation run yet", "Results appear here after the first run.")
