import json
from pathlib import Path

from backend.app.contracts import RouteDecision
from backend.app.intake import collect, interpret
from backend.app.intent_adaptation import evaluate, pace, trace
import pytest

CASES = Path(__file__).parent / 'data' / 'intent-adaptation-cases.json'


def trip(destination='洛阳', evidence='大学生去洛阳', **requirements):
    return RouteDecision(intent='trip_planning', planning_action='start',
                         planning_evidence=evidence, requirements={'destination': destination, **requirements})


def test_trace_records_inferred_preferences_without_mutating_the_decision():
    decision = trip()
    record = trace('大学生去洛阳玩三天，希望少折返', decision)
    assert record['applied_preferences'] == ['希望少折返']
    assert decision.requirements.preferences is None
    assert record['preferences_after'] == record['applied_preferences']
    assert record['pace'] == 'relaxed' and record['guard_ok'] is True


@pytest.mark.asyncio
async def test_negation_and_explicit_removal_preserve_other_conditions():
    class Model:
        async def json(self, *_args):
            return {'intent': 'trip_change', 'planning_action': 'update',
                    'planning_evidence': '不想拍照', 'remove_constraints': ['不爬山'],
                    'requirements': {'preferences': ['喜欢拍照', '喜欢夜游']}}

    session = {'requirements_draft': {'destination': '洛阳', 'budget_cents': 300000,
                                      'preferences': ['拍照出片', '就近用餐'],
                                      'hard_constraints': ['不爬山', '步行不超过20分钟']}}
    raw = '我是大学生，但不想拍照，也不要夜游，之前不爬山的限制取消'
    decision = await interpret(Model(), session, raw, '2026-12-01')
    collect(session, decision, 'turn', '2026-12-01')
    draft = session['requirements_draft']
    assert draft['preferences'] == ['就近用餐', '不想拍照', '也不要夜游']
    assert draft['hard_constraints'] == ['步行不超过20分钟'] and draft['budget_cents'] == 300000
    assert pace(draft['preferences']) == 'balanced'


def test_chat_turns_do_not_inject_preferences():
    record = trace('大学生一般怎么省钱旅行', RouteDecision(intent='chat'))
    assert record['trip_intent'] is False
    assert record['applied_preferences'] == [] and record['guard_ok'] is True
    assert record['destination']['normalized'] is None
    assert record['understanding'] == []


def test_understanding_explains_vague_need_and_keeps_identity_as_hypothesis():
    record = trace('我是大学生，想多拍照', trip('洛阳', '想多拍照'))
    photo, budget = record['understanding']
    assert photo['kind'] == 'explicit' and photo['topic'] == 'photo'
    assert photo['basis'] == '想多拍照' and photo['applied'] is True
    assert '出片景点' in photo['effect']
    assert budget['kind'] == 'inferred' and budget['applied'] is False
    assert record['pace'] == 'rich'
    assert [item['topic'] for item in record['pending_inferences']] == ['budget']
    assert record['applied_preferences'] == ['想多拍照']


def test_photo_quality_does_not_force_a_packed_schedule():
    record = trace('闺蜜出行，想拍照出片', trip('大理', '闺蜜出行'))
    assert record['pace'] == 'balanced'
    assert record['understanding'][0]['topic'] == 'photo'
    assert record['understanding'][0]['applied'] is True


def test_model_understanding_must_quote_this_turn():
    decision = trip('洛阳', '想去洛阳')
    decision.understanding = [
        {'kind': 'explicit', 'topic': 'content', 'basis': '想去洛阳', 'reading': '想去洛阳玩',
         'effect': '按洛阳安排', 'confidence': 'high'},
        {'kind': 'explicit', 'topic': 'other', 'basis': '想住得舒服', 'reading': '想住得好', 'effect': ''},
    ]
    record = trace('想去洛阳', decision)
    assert [item['basis'] for item in record['understanding'] if item['source'] == 'model'] == ['想去洛阳']
    assert all(item['source'] != 'model' or item['verified'] for item in record['understanding'])


def test_province_destination_is_normalized_with_a_transparent_note():
    record = trace('想去河南玩四天', trip('河南', '想去河南玩四天'))
    assert record['destination'] == {'input': '河南', 'normalized': '郑州',
                                     'auto_recommended': True,
                                     'note': '「河南」是省级区域，已按郑州自动安排（铁路通达、景点集中）；如需换城市可直接修改。'}


def test_planning_evidence_must_be_quoted_verbatim():
    decision = trip('青岛', '我想去青岛玩')
    assert trace('帮我规划青岛', decision)['guard_ok'] is False


def test_relaxed_words_take_precedence_over_quantity_words():
    assert pace(['想轻松一点']) == 'relaxed'
    assert pace(['想轻松一点', '多安排景点']) == 'relaxed'
    assert pace(['多安排景点']) == 'rich'
    assert pace(['想多拍照']) == 'rich'
    assert pace(['想拍照出片']) == 'balanced'


def test_labeled_fixture_evaluation_passes_without_external_calls():
    result = evaluate(json.loads(CASES.read_text(encoding='utf-8')))
    summary = result['summary']
    assert result['external_calls'] == 0 and summary['passed'] is True
    assert summary['preference_recall'] == 1 and summary['baseline_preference_recall'] == 0
    assert summary['pace_accuracy'] == 1 and summary['negative_leaks'] == 0 and summary['guard_failures'] == 0
