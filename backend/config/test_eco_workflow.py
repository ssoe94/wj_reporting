"""Exercise the real ECO router through Django's ordinary CI discovery."""
from unittest.mock import patch

from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import User
from django.db import IntegrityError
from rest_framework.test import APITestCase

from injection.models import EcoDetail, EcoPartSpec, EngineeringChangeOrder, UserProfile
from injection.test_eco_lookup import EcoLookupTests  # noqa: F401 - discover namespace tests


class EcoWorkflowTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create(username='editor')
        UserProfile.objects.update_or_create(user=self.user, defaults={'can_edit_development': True})
        self.client.force_authenticate(user=User.objects.get(pk=self.user.pk))
        self.part = EcoPartSpec.objects.create(part_no='AAN00843723', description='BASE')
        self.payload = {
            'id': None, 'version': None, 'removed_ids': [],
            'header': {'eco_no': 'EC-1', 'customer': 'ACME', 'inventory_finished': 0},
            'details': [
                {'id': None, 'part_id': self.part.pk, 'part_no': ' aan00843723 ',
                 'description': 'do not overwrite', 'change_details': 'Rev B', 'status': 'CLOSED'},
                {'id': None, 'part_id': None, 'part_no': 'aan00843724', 'description': 'COVER',
                 'model_code': '65UM', 'change_details': '', 'status': 'OPEN'},
            ],
        }

    def save(self, expected=201):
        r = self.client.post('/api/ecos/save/', self.payload, format='json')
        self.assertEqual(r.status_code, expected, r.data)
        return r.data

    def edit(self):
        eco = EngineeringChangeOrder.objects.get()
        data = self.client.get(f'/api/ecos/{eco.pk}/editor/').json()
        self.payload.update(id=eco.pk, version=data['version'], removed_ids=[], details=[
            {'id': d['id'], 'part_id': d['part']['id'], 'part_no': d['part']['part_no'],
             'change_details': d['change_details'], 'status': d['status']}
            for d in data['details']
        ])
        return data

    def test_permissions_lookup_does_not_register_and_invalid_inputs(self):
        viewer = User.objects.create(username='viewer')
        self.client.force_authenticate(user=viewer)
        self.save(403)
        self.assertEqual(self.client.get('/api/ecos/part-options/?q=aan').json()['count'], 1)
        found = self.client.post('/api/ecos/part-options/', {'numbers': ['aan00843723', 'x']}, format='json')
        self.assertEqual(found.json()['results'][0]['stock_state'], 'unlinked')
        self.assertEqual(self.client.get('/api/ecos/part-options/?page=-1').status_code, 400)
        self.assertEqual(self.client.post('/api/ecos/part-options/', {'numbers': ['x'] * 201}, format='json').status_code, 400)
        UserProfile.objects.update_or_create(user=viewer, defaults={'can_view_development': False})
        self.client.force_authenticate(user=User.objects.get(pk=viewer.pk))
        self.assertEqual(self.client.get('/api/ecos/part-options/').status_code, 403)
        self.client.force_authenticate(user=None)
        self.assertIn(self.client.get('/api/ecos/part-options/').status_code, [401, 403])
        self.assertFalse(EngineeringChangeOrder.objects.exists())
        self.assertEqual(EcoPartSpec.objects.count(), 1)

    def test_save_readback_filter_edit_remove_and_reopen(self):
        self.assertEqual(self.save()['status'], 'WIP')
        data = self.edit()
        self.assertEqual(data['header']['inventory_finished'], 0)
        self.assertIsNone(data['header']['inventory_material'])
        self.assertEqual([d['part']['description'] for d in data['details']], ['BASE', 'COVER'])
        self.assertEqual(data['details'][0]['change_details'], 'Rev B')
        self.assertEqual(data['details'][0]['status'], 'CLOSED')
        self.assertEqual(data['details'][1]['part']['part_no'], 'AAN00843724')
        self.assertEqual(self.client.get('/api/ecos/unified-search/?keyword=acme&status=WIP').json()['count'], 1)
        self.assertEqual(self.client.get('/api/ecos/unified-search/?status=OPEN').json()['count'], 0)
        first, last = self.payload['details']
        self.payload['details'] = [first]
        self.save(409)  # silent omission cannot delete rows
        self.payload['removed_ids'] = [last['id']]
        self.payload['header'] = {'customer': '', 'inventory_finished': None}
        self.assertEqual(self.save(200)['status'], 'CLOSED')
        self.assertEqual(EcoPartSpec.objects.count(), 2)
        self.assertEqual(EcoDetail.objects.get().pk, first['id'])
        header = self.edit()['header']
        self.assertIsNotNone(header['close_date'])
        self.assertIsNone(header['inventory_finished'])
        self.assertEqual(header['customer'], '')
        self.payload['details'][0]['status'] = 'OPEN'
        self.assertEqual(self.save(200)['status'], 'OPEN')
        self.assertEqual(self.edit()['header']['close_date'], header['close_date'])
        logs = self.client.get(f"/api/ecos/{header['id']}/history/").json()['results']
        self.assertEqual([l['action'] for l in logs], ['update', 'update', 'create'])
        self.assertEqual(logs[0]['actor'], self.user.username)
        self.assertIn({'field': 'customer', 'before': 'ACME', 'after': ''}, logs[1]['changes'])

    def test_concurrent_and_legacy_edits_do_not_overwrite(self):
        self.save()
        self.edit()
        self.payload['header'] = {'customer': 'New'}
        self.save(200)
        self.save(409)
        self.edit()
        EcoDetail.objects.filter(eco_part_spec=self.part).update(change_details='independent edit')
        self.save(409)
        self.assertEqual(EcoDetail.objects.get(eco_part_spec=self.part).change_details, 'independent edit')
        EcoDetail.objects.create(eco_header=EngineeringChangeOrder.objects.get())
        self.save(409)
        self.assertEqual(EcoDetail.objects.count(), 3)

    def test_preserve_legacy_fields_when_adding_to_existing(self):
        eco = EngineeringChangeOrder.objects.create(eco_no='Old', note='keep', form_type='TEMP')
        detail = EcoDetail.objects.create(eco_header=eco, eco_part_spec=self.part,
                                         change_reason='original', change_details='original', status='CLOSED')
        extra = self.payload['details'][-1]
        self.edit()
        self.payload['header'] = {'received_date': '2026-12-25'}
        self.payload['details'].append(extra)
        self.assertEqual(self.save(200)['status'], 'WIP')
        eco.refresh_from_db()
        detail.refresh_from_db()
        self.assertEqual((eco.note, eco.form_type), ('keep', 'TEMP'))
        self.assertEqual((detail.change_reason, detail.change_details, detail.status), ('original', 'original', 'CLOSED'))

    def test_reject_untrusted_changes_and_rollback_even_after_writes(self):
        self.payload['header']['status'] = 'CLOSED'
        self.save(400)
        del self.payload['header']['status']
        self.payload['header']['inventory_material'] = -1
        self.save(400)
        del self.payload['header']['inventory_material']
        self.payload['details'][1]['part_no'] = self.part.part_no
        self.save(400)
        self.payload['details'][1]['part_no'] = 'Z7'
        self.payload['details'][0]['part_id'] = None
        self.save(409)
        self.payload['details'][0]['part_id'] = self.part.pk
        with patch('injection.eco_workflow._log', side_effect=IntegrityError('audit unavailable')):
            self.save(409)
        self.assertFalse(EngineeringChangeOrder.objects.exists())
        self.assertFalse(EcoDetail.objects.exists())
        self.assertFalse(LogEntry.objects.exists())
        self.assertEqual(EcoPartSpec.objects.count(), 1)
