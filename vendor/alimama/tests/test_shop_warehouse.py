from datetime import date
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from scripts.shop_data import save
from scripts.shop_warehouse import LABELS, WAREHOUSE, categories, main_import, row, save_batch
from test_shop_data import sample


class WarehouseTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        save(self.db, sample(), '店铺')
        self.db.executescript(WAREHOUSE)
        self.db.executemany('INSERT OR REPLACE INTO dataset_catalog VALUES(?,?,?,?)', LABELS)
        self.db.commit()
        self.key = ('店铺', 'sycm.daily_items', '2026-11-24', 'rank')
        self.at = '2026-11-25T16:00:00+08:00'

    def test_warehouse_initializes_live_views_without_a_rank_export(self):
        with sqlite3.connect(':memory:') as blank, TemporaryDirectory() as stage:
            day = date(2026, 11, 24)
            missing = main_import(blank, Path(stage), '店铺', day, day)
            self.assertTrue(missing)
            self.assertEqual(blank.execute('SELECT * FROM latest_item_live_coverage').fetchall(), [])
            self.assertEqual(blank.execute('SELECT COUNT(*) FROM metric_dictionary').fetchone(), (14,))

    def test_repeat_null_and_unknown_metrics(self):
        rows = [row('123', '商品', {}, {'payAmt': {'value': 0, 'cycleCrc': -.25}, 'itmPv': {'value': None}, 'sellerToken': 'secret'})]
        for _ in range(2):
            save_batch(self.db, self.key, self.at, rows, 1)
        self.assertEqual(self.db.execute('SELECT metric,value,cycle_raw FROM warehouse_metric').fetchall(), [('payAmt', 0, -.25)])
        self.assertNotIn('secret', '\n'.join(self.db.iterdump()))
        self.assertEqual(self.db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_partial_refresh_never_wipes_complete_partition(self):
        save_batch(self.db, self.key, self.at, [row('123', '商品', {})], 1)
        save_batch(self.db, self.key, '2026-11-25T16:01:00+08:00', [], 1)
        self.assertEqual(self.db.execute('SELECT status,row_count FROM warehouse_batch').fetchone(), ('matched_count', 1))
        with self.assertRaises(ValueError):
            save_batch(self.db, self.key, self.at, [row('1',None,{}), row('1',None,{})], 2)

    def test_date_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            list(categories([{'statDate':{'value':'2026-11-23'}}], '2026-11-24'))

    def test_latest_catalog_uses_snapshot_key_not_file_timestamp(self):
        stamp='2026-11-25T15:00:00+08:00'
        key=('店铺','qn.item_catalog','2026-11-25',stamp)
        save_batch(self.db,key,self.at,[row('1','在售',{'state':'出售中'}),row('3','未上榜',{'state':'出售中'})],2)
        save_batch(self.db,(*key[:3],stamp+'/出售中'),self.at,[row('1','在售',{})],1)
        self.assertEqual(self.db.execute('SELECT item_id,present_in_rank FROM latest_item_live_coverage ORDER BY item_id').fetchall(), [('1',1),('3',0)])


if __name__=='__main__':
    unittest.main()
