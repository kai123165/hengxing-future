"""Keep the planning search space separate from a selected itinerary."""
from copy import deepcopy


def planning_view(plan):
    result=plan.model_copy(deep=True)
    pool={a.id:a for a in [*result.candidate_activities,*result.deferred_activities,*result.activities]}
    costs={c.id:c for c in [*result.candidate_costs,*result.costs]}
    result.activities=list(pool.values());result.costs=list(costs.values())
    result.deferred_activities=[];result.candidate_activities=[];result.candidate_costs=[]
    return result


def remember_candidates(plan,original):
    plan.candidate_activities=deepcopy(original.activities)
    plan.candidate_costs=deepcopy(original.costs)


def remove_candidates(plan,ids):
    for field in ('activities','deferred_activities','candidate_activities'):
        setattr(plan,field,[a for a in getattr(plan,field) if a.id not in ids])
