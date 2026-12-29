import unittest
from pirten_native import manager, settings


class OfflineEditor(unittest.TestCase):
    def test_coverage(self):
        page=manager.Manager.__new__(manager.Manager)
        fields=[]
        page.original=page.data=settings.parse(settings.TEMPLATE.encode())[0]
        for page.page in range(1,len(manager.PAGES)):
            fields.extend(page.fields())
            self.assertEqual(len(page.lines()),len(page.fields()))
        self.assertCountEqual(fields,settings.FIELDS)
        self.assertCountEqual(fields,manager.HINTS)

    def test_clipping(self):
        self.assertEqual(manager.clip('项目列表',5),'项目')
        self.assertEqual(manager.clip('项目列表',5,True),'列表')
        self.assertEqual(manager.clip('a\nb\x1bc',4),'abc')
        self.assertEqual(manager.clip('中文',0),'')
