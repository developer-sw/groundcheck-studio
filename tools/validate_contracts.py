"""Validate design schemas and synthetic examples, not the application runtime.

Run from the package root: python tools/validate_contracts.py
Requires jsonschema and PyYAML. No network, credentials, or production mutations.
"""
from pathlib import Path
import copy
import hashlib
import json
import math
import re
import yaml
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[1]

def reject_constant(value):
    raise ValueError(f'Non-finite JSON value: {value}')

def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'), parse_constant=reject_constant)

domain = read_json(ROOT / 'contracts/domain.schema.json')
api = yaml.safe_load((ROOT / 'contracts/openapi.yaml').read_text(encoding='utf-8'))
bundle = read_json(ROOT / 'fixtures/demo_bundle.json')
change = read_json(ROOT / 'fixtures/change_set.json')
day1 = read_json(ROOT / 'fixtures/day1_request.json')

def require(condition, message):
    if not condition:
        raise ValueError(message)

def schema_validate(value, name):
    schema = dict(domain, **{'$ref': '#/$defs/' + name})
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(value)

def finite_numbers(value):
    if isinstance(value, float):
        require(math.isfinite(value), 'Non-finite number')
    elif isinstance(value, dict):
        for item in value.values(): finite_numbers(item)
    elif isinstance(value, list):
        for item in value: finite_numbers(item)

def walk(value):
    yield value
    if isinstance(value, dict):
        for item in value.values(): yield from walk(item)
    elif isinstance(value, list):
        for item in value: yield from walk(item)

def check_bundle(b):
    schema_validate(b, 'DemoBundle')
    finite_numbers(b)
    pid = b['project']['project_id']
    for item in walk(b):
        if isinstance(item, dict) and 'project_id' in item:
            require(item['project_id'] == pid, 'Cross-project reference')
    entities = b['scene']['entities']
    entity_ids = {e['entity_id'] for e in entities}
    require(len(entity_ids) == len(entities), 'Duplicate entity ID')
    evidence_ids = {e['evidence_id'] for e in b['evidence']}
    sources = {s['source_version_id']: s for s in b['sources']}
    require(len(sources) == len(b['sources']), 'Duplicate source ID')
    require(set(b['source_manifest']['source_version_ids']) == set(sources), 'Source manifest mismatch')
    for s in sources.values():
        p = ROOT / s['storage_key']
        require(p.is_file(), 'Missing synthetic source')
        require(hashlib.sha256(p.read_bytes()).hexdigest() == s['sha256'], 'Source hash mismatch')
    for e in b['evidence']:
        require(e['source_version_id'] in sources, 'Missing evidence source')
        if e['quote']:
            original = (ROOT / sources[e['source_version_id']]['storage_key']).read_text(encoding='utf-8')
            require(e['quote'] in original, 'Quote not found in exact source')
    catalog_ids = {c['catalog_item_id'] for c in b['catalog']['items']}
    for item in walk(b):
        if not isinstance(item, dict): continue
        if 'evidence_ids' in item:
            require(set(item['evidence_ids']) <= evidence_ids, 'Unknown evidence reference')
        if all(k in item for k in ['key','value','unit','state']):
            if item['state'] == 'unknown':
                require(item['value'] is None, 'Unknown must be null, not zero')
            elif item['value'] is None:
                raise ValueError('Known or assumed value cannot be null')
    frame = b['frame']['frame_version_id']
    require(b['scene']['frame_version_id'] == frame == b['source_manifest']['frame_version_id'], 'Frame mismatch')
    for entity in entities:
        v = entity['vertical']
        if v['status'] == 'unknown':
            require(v['z_min_m'] is None and v['z_max_m'] is None, 'Unknown vertical must be null')
        else:
            require(v['z_min_m'] is not None and v['z_max_m'] is not None, 'Missing vertical interval')
            require(v['z_min_m'] <= v['z_max_m'], 'Inverted vertical interval')
        if entity['catalog_item_id'] is not None:
            require(entity['catalog_item_id'] in catalog_ids, 'Missing catalog item')
        if entity['geometry']['type'] == 'polygon':
            for ring in entity['geometry']['rings']:
                require(ring[0] == ring[-1], 'Polygon ring not closed')
                require(len({tuple(p) for p in ring[:-1]}) >= 3, 'Degenerate ring')
        # Detailed topology validation belongs to the backend geometry engine.
    context = b['review_context']
    pointers = {
        'scene_revision_id': ('scene','scene_revision_id'),
        'requirement_set_version_id': ('requirement_set','requirement_set_version_id'),
        'rule_pack_version_id': ('rule_pack','rule_pack_version_id'),
        'catalog_version_id': ('catalog','catalog_version_id'),
        'source_manifest_version_id': ('source_manifest','source_manifest_version_id'),
        'analysis_profile_version_id': ('analysis_profile','analysis_profile_version_id'),
    }
    for key, (section, identity) in pointers.items():
        require(context[key] == b[section][identity], f'Context mismatch: {key}')
    require(b['branch']['active_review_context_id'] == context['review_context_id'], 'Branch context mismatch')
    require(b['branch']['head_revision_id'] == context['scene_revision_id'], 'Branch scene mismatch')
    req_width = next(r for r in b['requirement_set']['requirements'] if r['requirement_id'] == 'req_width')['values'][0]['value']
    rule_width = next(r for r in b['rule_pack']['rules'] if r['rule_id'] == 'rule_walk_width')['parameters'][0]['value']
    require(req_width == rule_width, 'Requirement/rule parameter mismatch')
    for r in b['requirement_set']['requirements']:
        require(set(r['scope_entity_ids']) <= entity_ids, 'Missing requirement target')

checks = []
Draft202012Validator.check_schema(domain)
checks.append('domain schema syntax')
check_bundle(bundle)
checks.append('synthetic bundle schema and cross-references')
schema_validate(change, 'ChangeSet')
schema_validate(day1, 'CreateProposal')
checks.extend(['change-set sample schema','day1 request sample schema'])
require(change['base_review_context_id'] == bundle['review_context']['review_context_id'], 'Change base mismatch')
require(change['base_scene_revision_id'] == bundle['scene']['scene_revision_id'], 'Change scene mismatch')
objects = {e['entity_id']:e for e in bundle['scene']['entities']}
for command in change['commands']:
    require(command['entity_id'] in objects, 'Missing command target')
    require(not objects[command['entity_id']]['locked'], 'Fixture attempts locked edit')
require(sum(e['kind']=='tree' for e in objects.values()) == 8, 'Fixture tree count mismatch')
checks.append('change targets and baseline tree count')
for x,y,z in [(0,0,0),(5,8,2),(-2,12,-3),(0.01,-1.5,0.8)]:
    tx,ty,tz = x,z,-y
    back = tx,-tz,ty
    require(back == (x,y,z), 'Z-up/Y-up roundtrip mismatch')
checks.append('mathematical coordinate roundtrip examples')
require(800/1000 == 0.8, 'Unit example mismatch')
checks.append('mm-to-m example')
require(api['openapi'] == '3.1.0', 'Unexpected API dialect')
ids=[]
for path, verbs in api['paths'].items():
    for method, operation in verbs.items():
        ids.append(operation['operationId'])
        expected = set(re.findall(r'\{([^}]+)\}',path))
        actual = {p['name'] for p in operation.get('parameters',[]) if p['in']=='path'}
        require(expected == actual, 'Path parameter mismatch')
        if method in {'post','put','patch','delete'}:
            require(any(p['name']=='Idempotency-Key' and p.get('required') for p in operation['parameters']), 'Missing idempotency header')
require(len(ids) == len(set(ids)), 'Duplicate operation ID')
for item in walk(api):
    if isinstance(item,dict) and '$ref' in item:
        ref=item['$ref']
        require(ref.startswith('#/'), 'Unexpected external API reference')
        target=api
        for segment in ref[2:].split('/'):
            target=target[segment.replace('~1','/').replace('~0','~')]
checks.append('OpenAPI local references, paths, operation IDs and mutation headers')
for name, definition in api['components']['schemas'].items():
    Draft202012Validator.check_schema(definition)
checks.append('OpenAPI component JSON-schema syntax')

negative=[]
def rejected(name, modify):
    bad=copy.deepcopy(bundle);modify(bad)
    try:check_bundle(bad)
    except Exception:negative.append(name)
    else:raise ValueError('Invalid example was accepted: '+name)
rejected('unknown depth disguised as zero',lambda b: b['scene']['entities'][5]['properties'][1].update(value=0))
rejected('stale source manifest pointer',lambda b: b['review_context'].update(source_manifest_version_id='missing'))
rejected('cross-project context',lambda b: b['review_context'].update(project_id='another_project'))
rejected('duplicate entity ID',lambda b: b['scene']['entities'].append(copy.deepcopy(b['scene']['entities'][0])))
rejected('missing evidence reference',lambda b: b['scene']['entities'][0].update(evidence_ids=['missing']))
rejected('open polygon ring',lambda b: b['scene']['entities'][0]['geometry']['rings'][0].__setitem__(-1,[10,0]))
rejected('requirement/rule mismatch',lambda b: b['rule_pack']['rules'][0]['parameters'][0].update(value=1.8))
rejected('inverted vertical interval',lambda b: b['scene']['entities'][1]['vertical'].update(z_min_m=100))

report={'status':'passed','scope':'design contract consistency only; no app/HTTP/database/AI/geometry-engine runtime tested','positive_groups':len(checks),'negative_cases_rejected':len(negative),'api_operations':len(ids),'domain_definitions':len(domain['$defs']),'demo_entities':len(objects),'checks':checks,'negative_examples':negative}
print(json.dumps(report,ensure_ascii=False,indent=2))
