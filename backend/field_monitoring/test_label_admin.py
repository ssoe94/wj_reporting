from copy import deepcopy
from threading import Barrier, Thread
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from injection.models import UserProfile
from .label_format import digest
from .models import FieldLabelConfigRevision, FieldLabelPrintProof, FieldStation
from .test_device_api import ROOT, authenticate
from . import test_production_context as fixtures


PATH = ROOT + 'stations/imm11/label-config/'
PROOF = ROOT + 'label-proof/'
CONFIG = ROOT + 'station-config/'
LABEL = {'schema': 'wj.label-revision.v1', 'group': '70/75', 'parts': ['TEST75'], 'kind': 'fields',
         'body': [{'kind': 'text', 'x': 12, 'y': 5, 'height': 23, 'width': 14, 'text': '{part_no} {date_code} {serial}'},
                  {'kind': 'barcode', 'x': 50, 'y': 100, 'height': 70, 'module': 2, 'text': '{barcode}'}]}
DOC = {'parts': [{'part_no': 'TEST75', 'enabled': True, 'model_group': '75', 'side': 'A'}],
       'settings': {'model_groups': ['75'], 'ports': {'reader': 'COM9'}, 'printer': 'Fixture Printer'},
       'labels': [LABEL], 'reading_rules': [{'part_no': 'TEST75', 'prefix': 'TEST', 'min_length': 5, 'max_length': 45}]}


class LabelAdminTests(TestCase):
    create_station = fixtures.StationProductionContextTests.create_station

    def setUp(self):
        users = get_user_model().objects
        self.owner = users.create_superuser('label-owner', password='fixture')
        self.management = APIClient()
        authenticate(self.management, self.owner)
        self.url, self.token = self.create_station('imm11')
        _, self.other = self.create_station('other')
        self.editor = users.create_user('label-editor')
        Group.objects.create(name='field-label-editors').user_set.add(self.editor)
        UserProfile.objects.update_or_create(user=self.editor, defaults={'can_view_injection': True})
        self.edit = APIClient()
        authenticate(self.edit, self.editor)
        self.device = APIClient()
        self.device.credentials(HTTP_AUTHORIZATION='WJField ' + self.token)

    def save(self, version, document):
        return self.edit.put(PATH, {'expected_version': version, 'reason': 'Fixture setup', 'document': document}, format='json')

    def approve(self, version, evidence, client=None):
        return (client or self.management).post(PATH + 'approve/', {
            'expected_version': version, 'reason': 'Reviewed', 'evidence': evidence}, format='json')

    def record(self, version=1):
        row, = self.device.get(PROOF).data['labels']
        tag = row['challenge']
        body = {'version': version, 'digest': row['digest'], 'test_print_ref': 'P054-' + tag,
                'rescan_ref': 'R054-' + tag, 'scan': 'TEST:' + tag}
        result = self.device.post(PROOF, body, format='json')
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(self.device.post(PROOF, body, format='json').status_code, 200)
        return {'group': row['document']['group'], 'parts': row['document']['parts'],
                'test_print_ref': body['test_print_ref'], 'rescan_ref': body['rescan_ref']}

    def test_authenticated_lifecycle_traceability_and_approved_channel(self):
        self.assertIsNone(self.device.get(CONFIG).data['label_config'])
        result = self.save(0, DOC)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data['draft']['actor'], self.editor.username)
        self.assertFalse(result.data['can_approve'])
        self.assertIsNone(self.device.get(CONFIG).data['label_config'])
        self.assertEqual(self.approve(1, []).data['code'], 'physical_proof_required')
        self.assertEqual(self.approve(1, [], self.edit).status_code, 403)
        proof = self.record()
        self.assertEqual(self.approve(1, [{**proof,'rescan_ref':'manual'}]).data['code'], 'physical_proof_mismatch')
        result = self.approve(1, [proof])
        self.assertEqual(result.status_code, 200, result.data)
        self.assertIsNone(result.data['draft'])
        self.assertEqual(result.data['approved']['actor'], self.owner.username)
        self.assertEqual(self.device.get(CONFIG).data['label_config'],
                         {'version': 2, 'state': 'approved', 'document': DOC, 'digest': digest(DOC)})
        changed = deepcopy(DOC)
        changed['settings']['printer'] = 'Other Printer'
        self.save(2, changed)
        self.assertEqual(self.device.get(CONFIG).data['label_config']['version'], 2)
        self.assertEqual(self.approve(3, []).data['code'], 'physical_proof_required')
        self.assertEqual(self.approve(3, [self.record(3)]).status_code, 200)
        self.assertEqual(FieldLabelConfigRevision.objects.count(), 4)
        self.assertEqual(FieldLabelPrintProof.objects.count(), 2)
        self.assertEqual(self.management.delete(PATH).status_code, 405)

    def test_scope_auth_staleness_and_wrong_station_proof(self):
        root = ROOT + 'label-admin/stations/'
        self.assertEqual(APIClient().get(root).status_code, 401)
        self.assertEqual(self.edit.get(root).status_code, 200)
        self.assertEqual(self.edit.get(ROOT + 'stations/').status_code, 403)
        self.assertEqual(self.edit.get(PROOF).status_code, 401)
        self.assertEqual(self.device.get(root).status_code, 401)
        self.save(0, DOC)
        self.assertEqual(self.save(0, DOC).data, {'code': 'stale_version', 'version': 1})
        self.assertEqual(self.approve(0, []).status_code, 409)
        alien = APIClient()
        alien.credentials(HTTP_AUTHORIZATION='WJField ' + self.other)
        self.assertEqual(alien.get(PROOF).data['labels'], [])
        row, = self.device.get(PROOF).data['labels']
        payload = dict(version=1, digest=row['digest'], test_print_ref='x', rescan_ref='x', scan='TEST:DO-NOT-USE')
        self.assertEqual(alien.post(PROOF, payload, format='json').status_code, 409)
        self.assertEqual(self.device.post(PROOF, payload, format='json').status_code, 400)
        self.assertEqual(self.device.get(PROOF+'?station_id=other').status_code, 400)
        original = self.record()
        self.save(1, DOC)
        self.assertNotEqual(self.device.get(PROOF).data['labels'][0]['challenge'], row['challenge'])
        self.assertEqual(self.approve(2, [original]).data['code'], 'physical_proof_required')
        self.management.post(self.url + 'revoke-token/')
        self.assertEqual(self.device.get(PROOF).status_code, 401)
        self.editor.groups.clear()
        self.assertEqual(self.edit.get(PATH).status_code, 403)

    def test_restricted_preview_matches_field_grammar_and_scopes(self):
        preview = lambda label: self.edit.post(PATH+'preview/', {'label':label}, format='json')
        raw = {**LABEL, 'kind':'zpl', 'body':'^XA^FO12,5^A0N,23,14^FD{part_no} {date_code} {serial}^FS'
                                             '^FO50,100^BY2,3,70^BCN,70,N,N,N^FD{barcode}^FS^XZ'}
        self.assertEqual(preview(raw).data, preview(LABEL).data)
        self.assertEqual(preview(raw).data['elements'][1]['text'], 'TEST:DO-NOT-USE')
        self.assertEqual(preview({**raw,'body':raw['body'].replace('^XZ','^PQ99^XZ')}).status_code, 400)
        for change in ({'labels': [{**LABEL, 'parts': []}]}, {'labels': [LABEL, {**LABEL, 'group':'85'}]},
                       {'labels': [{**LABEL, 'parts':['UNKNOWN']}]}, {'serial_floor': 1},
                       {'parts': [{**DOC['parts'][0], 'enabled':False}]},
                       {'settings': {**DOC['settings'], 'ports': {'scanner_a':'COM1', 'scale':'COM1'}}},
                       {'reading_rules': [{**DOC['reading_rules'][0],'max_length':0}]}):
            self.assertEqual(self.save(0, {**DOC, **change}).status_code, 400)
        invalid = deepcopy(DOC)
        invalid['parts'][0]['part_no'] = 'MAM66002511'
        invalid['labels'][0]['parts'] = ['MAM66002511']
        invalid['reading_rules'] = []
        self.assertEqual(self.save(0, invalid).data['code'], 'weight_count_only')

    def test_85_and_75_require_independent_proof_on_change(self):
        doc = deepcopy(DOC)
        doc['settings']['model_groups'].append('85')
        doc['parts'].append(dict(part_no='TEST85', enabled=True, model_group='85',side='B'))
        doc['labels'].append({**LABEL,'parts':['TEST85'],'group':'85'})
        self.assertEqual(self.save(0, doc).status_code, 200)
        proofs = self.device.get(PROOF).data['labels']
        self.assertEqual(len({p['challenge'] for p in proofs}), 2)
        self.assertEqual({p['document']['group'] for p in proofs}, {'70/75','85'})
        self.assertEqual(self.approve(1, []).status_code, 400)

    def test_reader_rule_and_lane_changes_need_fresh_proof(self):
        doc = deepcopy(DOC)
        self.save(0, doc)
        self.assertEqual(self.approve(1, [self.record()]).status_code, 200)
        doc['reading_rules'][0]['prefix'] = 'TEST75'
        self.save(2, doc)
        self.assertEqual(self.approve(3, []).data['code'], 'physical_proof_required')
        self.assertEqual(self.approve(3, [self.record(3)]).status_code, 200)
        doc['settings']['ports']['scanner_a'] = 'COM12'
        self.save(4, doc)
        self.assertEqual(self.approve(5, []).data['code'], 'physical_proof_required')
        self.assertEqual(self.approve(5, [self.record(5)]).status_code, 200)
        doc['settings']['ports']['scale'] = 'COM7'
        self.save(6, doc)
        self.assertEqual(self.approve(7, []).status_code, 200)


@skipUnless(connection.vendor == 'postgresql', 'Requires row-level locking')
class ConcurrentLabels(TransactionTestCase):
    def test_two_drafts_same_base(self):
        user = get_user_model().objects.create_superuser('race-owner',password='fixture')
        FieldStation.objects.create(station_id='imm11',display_name='fixture',created_by=user)
        barrier, statuses = Barrier(2), []
        def writer():
            close_old_connections()
            try:
                client = APIClient()
                authenticate(client, get_user_model().objects.get(pk=user.pk))
                barrier.wait(timeout=10)
                response = client.put(PATH, {'expected_version':0, 'reason':'race','document':DOC},format='json')
                statuses.append(response.status_code)
            finally:
                close_old_connections()
        threads = [Thread(target=writer) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(sorted(statuses), [200,409])
        self.assertEqual(FieldLabelConfigRevision.objects.count(), 1)
