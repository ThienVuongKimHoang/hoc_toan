# Nguồn danh sách từ cho `scripts/build_ielts_vocab.py`

Chỉ dùng **headword** (và nhóm/sublist). Nghĩa tiếng Việt, câu ví dụ, collocation, họ từ
trong `frontend/src/data/vocabulary.js` đều do AI sinh, không chép từ điển hay sách.

- `awl.json`: **Academic Word List**, Averil Coxhead (2000), *A New Academic Word List*,
  TESOL Quarterly 34(2). 570 họ từ chia 10 sublist. Parse từ bản text trong
  github.com/TheoSeo93/Academic_Words_list (`data/AWL.txt`), gồm headword, sublist
  và các dạng trong họ từ.
- `nawl_stats.csv`: **New Academic Word List 1.2**, Browne, C., Culligan, B. & Phillips, J.,
  newgeneralservicelist.com. Giấy phép Creative Commons Attribution-ShareAlike 4.0.
