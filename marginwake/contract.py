from .exemptions import normalize as normalize_exemptions
from .policy import normalize_policy
from .roster import normalize_sources
from .wire import key, label, object_with


def normalize_contract(value):
    object_with(value, 'id title policy sources exemptions', '工作区契约')
    sources = normalize_sources(value['sources'])
    source_ids = {entry['id'] for entry in sources}
    return {
        'id': key(value['id'], '工作区标识'), 'title': label(value['title'], '工作区名称'),
        'policy': normalize_policy(value['policy']), 'sources': sources,
        'exemptions': normalize_exemptions(value['exemptions'], source_ids),
    }
