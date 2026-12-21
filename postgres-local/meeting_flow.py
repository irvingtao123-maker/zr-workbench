"""Compatibility entry points for local follow-up."""
import minutes_ai

def prepare(c):
    minutes_ai.prepare(c)

def project(rows,tasks,nodes):
    minutes_ai.apply(rows,tasks,nodes)
