import io, re, sys, pathlib

def check(p):
    t = pathlib.Path(p).read_text(encoding='utf-8', errors='replace')
    olds = ['张三', '王小明', '王海峰', '孙丽', '周强', '钱伟', '赵德海', '李晓梅', '张伟', '刘芳', '陈志强', '赵敏', '周海燕']
    news = ['刘跃娟', '白雪峰', '崔文娟', '赵峻', '李学沧', '韩晓乐', '邢开原', '毕禛', '张秀秀', '079052', '030546', '004008']
    print(f'== {p} ==')
    print('  old names found:', [n for n in olds if n in t] or 'NONE')
    print('  new names found:', [n for n in news if n in t] or 'NONE')

for p in sys.argv[1:]:
    check(p)
