import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from PIL import Image
from caesrbench.tasks.d2_3_hand_motion.ingest_review import validate_response, ingest

class ReviewIngestionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        Image.new('L',(20,20)).save(self.root/'image.png')
        sha=hashlib.sha256((self.root/'image.png').read_bytes()).hexdigest()
        self.packet={'version':'v1','views':[dict(episode='original',camera_id='c',time=1,image='image.png',image_sha256=sha,
            points=[dict(target='left',joint_index=16,xy=[2,3],original_xy=[2,3],visibility='visible',uncertainty_px=3,decision='pending')],
            mask_records=[dict(target='left',foreground='image.png',support='image.png',foreground_sha256=sha,support_sha256=sha,boundary_uncertainty_px=3,decision='pending')])]}
        self.response=copy.deepcopy(self.packet);self.response['reviewer']='Human'
    def validate(self):return validate_response(self.packet,self.response,self.root)
    def test_accept_preserves_edited_coordinates(self):
        p=self.response['views'][0]['points'][0];p['decision']='accept';p['xy']=[5,6]
        self.assertEqual(self.validate()['edited_landmark_coordinates'],1)
    def test_identity_and_hash_tampering_rejected(self):
        self.response['views'][0]['points'][0]['joint_index']=17
        with self.assertRaises(ValueError):self.validate()
        self.response=copy.deepcopy(self.packet);self.response['reviewer']='Human';(self.root/'image.png').write_bytes(b'changed')
        with self.assertRaises(ValueError):self.validate()
    def test_hidden_and_out_of_bounds_not_scored(self):
        p=self.response['views'][0]['points'][0];p['decision']='accept';p['visibility']='occluded'
        with self.assertRaises(ValueError):self.validate()
        p['visibility']='visible';p['xy']=[22,3]
        with self.assertRaises(ValueError):self.validate()
    def test_mask_note_is_not_pixel_correction(self):
        m=self.response['views'][0]['mask_records'][0];m['decision']='correct';m['notes']='please align contour'
        self.assertEqual(self.validate()['mask_corrections_without_pixels'],1)
    def test_ingestion_omits_rejected_masks_and_preserves_input(self):
        self.response['views'][0]['points'][0]['decision']='accept'
        self.response['views'][0]['mask_records'][0]['decision']='needs-correction'
        (self.root/'records.json').write_text(json.dumps(self.packet))
        response=self.root/'response.json';response.write_text(json.dumps(self.response));before=response.read_bytes()
        result=ingest(self.root,response,self.root/'result')
        bundle=json.loads((self.root/'result/original-reviewed-annotations.json').read_text())
        self.assertEqual(bundle['views'][0]['masks'],{})
        self.assertFalse(result['qualified']);self.assertEqual(len(result['mask_blockers']),1)
        self.assertEqual(response.read_bytes(),before)
    def test_boolean_coordinates_and_structured_notes_rejected(self):
        p=self.response['views'][0]['points'][0];p['decision']='accept';p['xy']=[True,3]
        with self.assertRaises(ValueError):self.validate()
        p['xy']=[2,3];p['notes']={'unexpected':'value'}
        with self.assertRaises(ValueError):self.validate()
    def test_partial_decisions_remain_pending(self):
        self.assertEqual(self.validate()['points:pending'],1)

if __name__=='__main__':unittest.main()
