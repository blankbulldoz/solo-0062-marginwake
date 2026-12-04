from . import compare, corrections, evidence, readings, trace, workspaces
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
            return {'contract': contract, 'revision': revision, 'evidence': evidence.recent(conn, workspace),
                    'corrections': corrections.history(conn, workspace)}

    def append(self, workspace, body):
        with self.db.session(write=True) as conn:
            contract, revision = workspaces.get(conn, workspace)
            return readings.append(conn, contract, revision, body)

    def correction_preview(self, workspace, body):
        with self.db.session() as conn:
            contract, revision = workspaces.get(conn, workspace)
            request = corrections.parse_request(body, {source['id'] for source in contract['sources']},
                                                commit=False)
            preview, _ = corrections.plan(conn, contract, revision, request)
            return preview

    def correction_commit(self, workspace, body):
        with self.db.session(write=True) as conn:
            contract, revision = workspaces.get(conn, workspace)
            request = corrections.parse_request(body, {source['id'] for source in contract['sources']},
                                                commit=True)
            return corrections.commit(conn, contract, revision, request)

    def correction_history(self, workspace):
        with self.db.session() as conn:
            workspaces.get(conn, workspace)
            return {'corrections': corrections.history(conn, workspace)}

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
