# -*- coding: utf-8 -*-
"""便签写入器（离线录音 → 便签）

海信便签 com.hmct.hsmemo 的 memo_content.content 是 Java 序列化的
java.util.ArrayList<PartitionItem>，PartitionItem 字段顺序：
    isChecked(Z) mImgType(I) mType(I) mVoiceTime(J) mFilePath(String)
    mPaintArray(PaintArray) mText(String) mWriteMap(WriteMap)

实测 mType: 0=文字  2=录音
句柄表（固定，与系统自带数据一致）：
    0x7E0000 ArrayList 的 ObjectStreamClass
    0x7E0001 ArrayList 实例
    0x7E0002 PartitionItem 的 ObjectStreamClass
    0x7E0003 String 的 ObjectStreamClass

本文件只做「生成 blob / 插入一行」，不直接碰设备。
"""
import sqlite3
import struct
import sys
import time

ARRAYLIST_DESC = (
    b'\xac\xed\x00\x05'          # STREAM_MAGIC + STREAM_VERSION
    b'\x73'                       # TC_OBJECT
    b'\x72\x00\x13java.util.ArrayList'
    b'\x78\x81\xd2\x1d\x99\xc7\x61\x9d\x03\x00\x01'
    b'\x49\x00\x04size'
    b'\x78\x70'                   # TC_ENDBLOCKDATA, TC_NULL(super)
)

ITEM_DESC = (
    b'\x73'                       # TC_OBJECT
    b'\x72\x00\x27com.hmct.hsmemo.providers.PartitionItem'
    b'\xa1\xf2\x4e\xcb\x3e\x0c\xc0\xce'
    b'\x02\x00\x08'
    b'\x5a\x00\x09isChecked'
    b'\x49\x00\x08mImgType'
    b'\x49\x00\x05mType'
    b'\x4a\x00\x0amVoiceTime'
    b'\x4c\x00\x09mFilePath\x74\x00\x12Ljava/lang/String;'
    b'\x4c\x00\x0bmPaintArray\x74\x00\x26Lcom/hmct/hsmemo/providers/PaintArray;'
    b'\x4c\x00\x05mText\x71\x00\x7e\x00\x03'
    b'\x4c\x00\x09mWriteMap\x74\x00\x24Lcom/hmct/hsmemo/providers/WriteMap;'
    b'\x78\x70'
)

ITEM_REF = b'\x73\x71\x00\x7e\x00\x02'   # TC_OBJECT + 引用已声明的 PartitionItem 类描述


def _str(s):
    if s is None:
        return b'\x70'                    # TC_NULL
    b = s.encode('utf-8')
    return b'\x74' + struct.pack('>H', len(b)) + b


def partition_item(mtype=0, text=None, file_path=None, voice_time=0,
                   img_type=0, checked=False, first=False):
    """生成一个 PartitionItem 的序列化字节。first=True 时同时写出类描述。"""
    head = ITEM_DESC if first else ITEM_REF
    return (head
            + (b'\x01' if checked else b'\x00')
            + struct.pack('>i', img_type)
            + struct.pack('>i', mtype)
            + struct.pack('>q', voice_time)
            + _str(file_path)
            + b'\x70'                      # mPaintArray = null
            + _str(text)
            + b'\x70')                     # mWriteMap = null


def build_content(text, voice_path=None, voice_seconds=0):
    """一条便签：文字 + （可选）录音附件 + 末尾空段。"""
    items = [partition_item(0, text=text or '', first=True)]
    if voice_path:
        items.append(partition_item(2, file_path=voice_path,
                                    voice_time=int(voice_seconds)))
    items.append(partition_item(0, text=''))
    body = b''.join(items)
    return (ARRAYLIST_DESC
            + struct.pack('>i', len(items))
            + b'\x77\x04' + struct.pack('>i', len(items))   # blockdata: size
            + body
            + b'\x78')                     # TC_ENDBLOCKDATA：ArrayList 对象收尾


def insert_memo(db_path, all_text, content, modify_time=None):
    if modify_time is None:
        modify_time = int(time.time() * 1000)
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute(
        'insert into memo_content(content,snap_shot,point_level,skin_level,set_top,'
        'modify_time,all_text,has_alarm,alarm_time,attachment_order,is_lunar) '
        'values(?,?,?,?,?,?,?,?,?,?,?)',
        (content, None, 0, 0, 0, modify_time, all_text, 0, 0, '', 0))
    new_id = cur.lastrowid
    conn.commit()
    conn.close()
    return new_id


if __name__ == '__main__':
    # 自检：把系统自带的两条已知样本重新构造出来，逐字节比对
    sample_voice = bytes.fromhex(
        'aced0005737200136a6176612e7574696c2e41727261794c6973747881d21d99c7619d'
        '03000149000473697a6578700000000377040000000373720027636f6d2e686d6374'
        '2e68736d656d6f2e70726f7669646572732e506172746974696f6e4974656da1f24e'
        'cb3e0cc0ce0200085a00096973436865636b65644900086d496d6754797065490005'
        '6d547970654a000a6d566f69636554696d654c00096d46696c65506174687400124c'
        '6a6176612f6c616e672f537472696e673b4c000b6d5061696e744172726179740026'
        '4c636f6d2f686d63742f68736d656d6f2f70726f7669646572732f5061696e744172'
        '7261793b4c00056d5465787471007e00034c00096d57726974654d61707400244c63'
        '6f6d2f686d63742f68736d656d6f2f70726f7669646572732f57726974654d61703b'
        '787000000000000000000000000000000000007070740000707371007e0002000000'
        '000000000002000000000000000474003d2f646174612f757365722f302f636f6d2e'
        '686d63742e68736d656d6f2f66696c65732f564f4943452f72656331373334333730'
        '3137353637312e616d727070707371007e0002000000000000000000000000000000'
        '00000070707400007078')
    built = build_content('', '/data/user/0/com.hmct.hsmemo/files/VOICE/'
                              'rec1734370175671.amr', 4)
    # 系统样本里前面还有一个空段，这里按同样布局拼一遍比对
    order = ([partition_item(0, text='', first=True),
              partition_item(2, file_path='/data/user/0/com.hmct.hsmemo/files/VOICE/'
                                          'rec1734370175671.amr', voice_time=4),
              partition_item(0, text='')])
    blob = (ARRAYLIST_DESC + struct.pack('>i', 3)
            + b'\x77\x04' + struct.pack('>i', 3) + b''.join(order))
    print('长度', len(blob), '样本', len(sample_voice), '一致' if blob == sample_voice else '不一致')
    if blob != sample_voice:
        for i, (a, b) in enumerate(zip(blob, sample_voice)):
            if a != b:
                print('首个差异 @', i, hex(a), hex(b))
                print(repr(blob[max(0, i - 20):i + 20]))
                print(repr(sample_voice[max(0, i - 20):i + 20]))
                break
        sys.exit(1)
