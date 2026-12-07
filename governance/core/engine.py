"""
Core Governance Engine Wrapper
==============================
Task ID: T-GOV-F01
Candidate: Ansh Gupta (Product Governance: BHIV)
"""
from governance.evaluation_engine.rule_engine import MasterDBRuleEngine, EvaluationRubric, BiotechRuleEngine


class CoreGovernanceEngine(MasterDBRuleEngine):
    """Core evaluation engine wrapper providing deterministic rule evaluations."""
    pass
