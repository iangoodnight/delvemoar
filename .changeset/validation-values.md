---
"delvemoar": patch
---

### Security

- API: a 422 no longer repeats what was sent. Its `developerMessage`
  now says where each problem is and what is wrong there, such as
  `body.password: String should have at least 8 characters`, for the
  first 20 problems. It used to quote each rejected value, a password
  included. (#178)
- API: an error report no longer quotes the stored text that caused
  the error, such as a book's description. (#178)
