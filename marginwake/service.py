from . import compare, evidence, history, readings, trace, workspaces
from .contract import normalize_contract
from .database import Database
from .errors import Problem
from .report import compute
from .wire import integer, key, object_with


class Service:
    def __init__(self, path):
        self.db = Database(path)

    def list_workspaces(self):
        with self.db.session() as conn:
            return workspaces.directory(conn)

    def register(self, body):
        contract = normalize_contract(body)
        with self.db.session(write=True) as conn:
            return workspaces.register(conn, contract)

    def details(self, workspace):
        with self.db.session() as conn:
            contract, revision = workspaces.get(conn, workspace)
            return {'contract': contract, 'revision': revision, 'evidence': evidence.recent(conn, workspace)}

    def append(self, workspace, body):
        with self.db.session(write=True) as conn:
            contract, revision = workspaces.get(conn, workspace)
            return readings.append(conn, contract, revision, body)

    def assessment(self, workspace, end, revision=None):
        with self.db.session() as conn:
            contract, current = workspaces.get(conn, workspace)
            at = workspaces.resolve_revision(revision, current)
            return self._compute(conn, contract, at, end)

    def contrast(self, workspace, end, origin, target):
        with self.db.session() as conn:
            contract, current = workspaces.get(conn, workspace)
            left = workspaces.resolve_revision(origin, current)
            right = workspaces.resolve_revision(target, current)
            return compare.compare(self._compute(conn, contract, left, end), self._compute(conn, contract, right, end))

    def burn_history(self, workspace, start, end, trigger_limit, recover_limit, revision=None):
        with self.db.session() as conn:
            contract, current = workspaces.get(conn, workspace)
            at = workspaces.resolve_revision(revision, current)
            earliest = max(contract['policy']['long_window'], contract['policy']['budget_window'])
            start = integer(start, '履历起点', earliest)
            end = integer(end, '履历终点', start)
            trigger_limit = integer(trigger_limit, '连续超限分钟', 1, 100_000)
            recover_limit = integer(recover_limit, '连续清除分钟', 1, 100_000)
            return history.build(contract, readings.read(conn, workspace, at), at,
                                 start, end, trigger_limit, recover_limit)

    def explain(self, workspace, end, source, revision=None):
        with self.db.session() as conn:
            contract, current = workspaces.get(conn, workspace)
            at = workspaces.resolve_revision(revision, current)
            end = integer(end, '核算结束分钟', contract['policy']['budget_window'])
            return trace.explain(contract, readings.read(conn, workspace, at), at, end, source)

    def seal(self, workspace, body):
        object_with(body, 'change_ref end revision', '发布依据请求')
        ref = key(body['change_ref'], '变更编号')
        end = integer(body['end'], '核算结束分钟', 1)
        revision = integer(body['revision'], '确认水位')
        with self.db.session(write=True) as conn:
            contract, current = workspaces.get(conn, workspace)
            existing = evidence.lookup_request(conn, workspace, ref, end, revision)
            if existing:
                return existing
            if revision != current:
                raise Problem('观测水位已变化，刷新核算后再封存', 409)
            return evidence.save(conn, evidence.build(ref, self._compute(conn, contract, revision, end)))

    def download(self, workspace, identity):
        with self.db.session() as conn:
            workspaces.get(conn, workspace)
            return evidence.load(conn, workspace, identity)

    def verify(self, workspace, packet):
        with self.db.session() as conn:
            contract, current = workspaces.get(conn, workspace)
            evidence.validate(packet, workspace, current)
            return evidence.confirm(packet, self._compute(conn, contract, packet['revision'], packet['end']))

    @staticmethod
    def _compute(conn, contract, revision, end):
        end = integer(end, '核算结束分钟', contract['policy']['budget_window'])
        return compute(contract, readings.read(conn, contract['id'], revision), revision, end)
