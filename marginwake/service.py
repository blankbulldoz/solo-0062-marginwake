from . import compare, evidence, exemptions, readings, trace, workspaces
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
            return {'contract': contract, 'revision': revision,
                    'caliber': exemptions.current(conn, workspace),
                    'calibers': exemptions.listing(conn, contract),
                    'evidence': evidence.recent(conn, workspace)}

    def append(self, workspace, body):
        with self.db.session(write=True) as conn:
            contract, revision = workspaces.get(conn, workspace)
            return readings.append(conn, contract, revision, body)

    def assessment(self, workspace, end, revision=None, caliber=None):
        with self.db.session() as conn:
            contract, current = workspaces.get(conn, workspace)
            at = workspaces.resolve_revision(revision, current)
            return self._compute(conn, contract, at, end, caliber)

    def contrast(self, workspace, end, origin, target, origin_caliber=None, target_caliber=None):
        if (origin_caliber is None) != (target_caliber is None):
            raise Problem('对照口径须成对给出')
        with self.db.session() as conn:
            contract, current = workspaces.get(conn, workspace)
            left = workspaces.resolve_revision(origin, current)
            right = workspaces.resolve_revision(target, current)
            if left >= right:
                raise Problem('起始观测水位须小于对照水位')
            if origin_caliber is None:
                return compare.compare(self._compute(conn, contract, left, end),
                                       self._compute(conn, contract, right, end))
            _, origin_set = exemptions.resolve(conn, contract, origin_caliber)
            _, target_set = exemptions.resolve(conn, contract, target_caliber)
            return self._cross(conn, contract, current, end, left, right,
                               origin_set, target_set, origin_caliber, target_caliber)

    def preview_exemptions(self, workspace, body):
        object_with(body, 'end origin target exemptions', '豁免预演')
        with self.db.session() as conn:
            contract, current = workspaces.get(conn, workspace)
            source_ids = {source['id'] for source in contract['sources']}
            draft = exemptions.normalize(body['exemptions'], source_ids)
            top = exemptions.current(conn, workspace)
            _, active = exemptions.resolve(conn, contract, top)
            result = self._cross(conn, contract, current, body['end'], body['origin'], body['target'],
                                 active, draft, top, '草案', draft=True)
            result['exemptions'] = draft
            return result

    def confirm_exemptions(self, workspace, body):
        with self.db.session(write=True) as conn:
            contract, _ = workspaces.get(conn, workspace)
            return exemptions.confirm(conn, contract, body)

    def explain(self, workspace, end, source, revision=None, caliber=None):
        with self.db.session() as conn:
            contract, current = workspaces.get(conn, workspace)
            at = workspaces.resolve_revision(revision, current)
            _, exempt_set = exemptions.resolve(conn, contract, caliber)
            view = {**contract, 'exemptions': exempt_set}
            end = integer(end, '核算结束分钟', contract['policy']['budget_window'])
            return trace.explain(view, readings.read(conn, workspace, at), at, end, source)

    def seal(self, workspace, body):
        object_with(body, 'change_ref end revision', '发布依据请求', 'caliber')
        ref = key(body['change_ref'], '变更编号')
        end = integer(body['end'], '核算结束分钟', 1)
        revision = integer(body['revision'], '确认水位')
        with self.db.session(write=True) as conn:
            contract, current = workspaces.get(conn, workspace)
            top = exemptions.current(conn, workspace)
            caliber = integer(body.get('caliber', top), '维护口径', 0, top)
            existing = evidence.lookup_request(conn, workspace, ref, end, revision, caliber)
            if existing:
                return existing
            if revision != current:
                raise Problem('观测水位已变化，刷新核算后再封存', 409)
            if caliber != top:
                raise Problem('维护口径已变化，刷新核算后再封存', 409)
            report = self._compute(conn, contract, revision, end, caliber)
            return evidence.save(conn, evidence.build(ref, report, caliber))

    def download(self, workspace, identity):
        with self.db.session() as conn:
            workspaces.get(conn, workspace)
            return evidence.load(conn, workspace, identity)

    def verify(self, workspace, packet):
        with self.db.session() as conn:
            contract, current = workspaces.get(conn, workspace)
            top = exemptions.current(conn, workspace)
            evidence.validate(packet, workspace, current, top)
            report = self._compute(conn, contract, packet['revision'], packet['end'], packet['caliber'])
            return evidence.confirm(packet, report)

    def _cross(self, conn, contract, current, end, origin, target,
               origin_set, target_set, origin_caliber, target_caliber, draft=False):
        origin = workspaces.resolve_revision(origin, current)
        target = workspaces.resolve_revision(target, current)
        if origin >= target:
            raise Problem('起始观测水位须小于对照水位')
        end = integer(end, '核算结束分钟', contract['policy']['budget_window'])
        origin_view = {**contract, 'exemptions': origin_set}
        target_view = {**contract, 'exemptions': target_set}
        origin_readings = readings.read(conn, contract['id'], origin)
        target_readings = readings.read(conn, contract['id'], target)
        cells = {
            'base': compute(origin_view, origin_readings, origin, end),
            'observation': compute(origin_view, target_readings, target, end),
            'caliber': compute(target_view, origin_readings, origin, end),
            'both': compute(target_view, target_readings, target, end),
        }
        meta = {'end': end, 'origin': origin, 'target': target,
                'origin_caliber': origin_caliber, 'target_caliber': target_caliber, 'draft': draft}
        kept = evidence.at_end(conn, contract['id'], end)
        return compare.cross(cells, contract['sources'], (origin_view, target_view),
                             target_readings, meta, kept)

    @staticmethod
    def _compute(conn, contract, revision, end, caliber=None):
        end = integer(end, '核算结束分钟', contract['policy']['budget_window'])
        _, exempt_set = exemptions.resolve(conn, contract, caliber)
        view = {**contract, 'exemptions': exempt_set}
        return compute(view, readings.read(conn, contract['id'], revision), revision, end)
