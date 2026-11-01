"""
Face Recognition Verification - standalone demo for the Blockchain
Based Voting System final-year project.

This demo simulates ONE check from the final project: at voter
activation time, the voter's LIVE photo is compared against the photo
stored in their NADRA record. If the faces match, activation proceeds;
if not, it stops.

It is fully standalone: no connection to the voting system, no login,
no database of citizens. Everything runs locally on this machine.

Privacy by design: both photos are saved only for the few seconds the
comparison takes and are DELETED immediately after each verification.
Nothing is uploaded anywhere - DeepFace runs 100% on this laptop.

Run:  python app.py     then open http://127.0.0.1:5002
"""

import base64
import os
import uuid

from flask import Flask, render_template_string, request
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")

MODEL_NAME = "ArcFace"          # face recognition model used by DeepFace
# ArcFace replaced Facenet on 2026-10-31: in tests on the owner's
# own photos, Facenet failed an angled/side-lit photo of the SAME
# person (distance 0.97 vs threshold 0.40) while ArcFace matched
# all of them (0.24-0.30 vs 0.68) and still rejected strangers.
# Face detectors, tried in order. "yunet" is a modern detector from the
# OpenCV stack (one-time 233 KB model download) and passed every test,
# while the built-in "opencv" Haar cascade missed ordinary photos.
# (mediapipe was tried and dropped: mediapipe 1.x removed the legacy
# API that DeepFace calls.) If a backend is unavailable, the next runs.
DETECTOR_BACKENDS = ("yunet", "opencv")
# Match threshold for ArcFace cosine distance - CALIBRATED IN TESTING:
# DeepFace's ArcFace default (0.68) is too loose: two complete
# strangers scored 0.6503 and were wrongly declared a MATCH. Genuine
# same-person pairs scored 0.06-0.30 and every stranger pair scored
# 0.65+, so this demo decides at 0.50, with margin on both sides.
MATCH_THRESHOLD = 0.50

# Tiny built-in test photo (a fictional face) used only by the
# startup self-check in __main__, so the console can report whether
# face detection works on this machine before the user tries.
SELFTEST_JPEG_B64 = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAoHBwgHBgoICAgLCgoLDhgQDg0NDh0VFhEYIx8lJCIf"
    "IiEmKzcvJik0KSEiMEExNDk7Pj4+JS5ESUM8SDc9Pjv/2wBDAQoLCw4NDhwQEBw7KCIoOzs7Ozs7"
    "Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozv/wAARCAEAAQADASIA"
    "AhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQA"
    "AAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3"
    "ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWm"
    "p6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEA"
    "AwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSEx"
    "BhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElK"
    "U1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3"
    "uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD1Wiii"
    "gApMClooASloooAKMUtFACUUUUAFFFFABRSZwcZqtcapYWilri9giAOPmkAoAtUVyWofEvw5YSvF"
    "9ped1/54oWB/HpWT/wALfsA3/IMnZfUOAT+B6UAeh0tcNB8WdCdkEsF1GG+8dgO38jzWjbfETwzc"
    "yBBfFGI43oQPzoA6el4qnaatp1+P9FvYZj1wjgn8qsgjPJoAfRSZooAWiiigBCKOKKKACiikoAMU"
    "tFFABRSUUALRRRQAUUUUAFFFLQAUUUUAJRRUc0yQRNI5AVRkk0ASVyXif4g6b4ddrYo1xdbchI2B"
    "Cn39K4Txl8RdQ1K7ksNKuPKtFOCYvvSfj6Vw4+Qbpzlicgk5/wD10AdBrXjrXPED7Hfy4RxiJMD8"
    "zWE8qk/OzuT0OTTGm83A3kDsijiozLlRHwg6fc6/jQBKPl+YCHjsetO8wggs2DjqCMiq+xFYhiAn"
    "TKU8Ky7gp25/i3f0oAc1w+4bpcHrg8U9sFC5+de+eq/jUcru5CTeW5HA+XoPxpIysJ+UqpPUjkEU"
    "ATQ3E9s4ktpm3LyCScqfYiuj0r4ka9prpHcSG7iXosp+YfRv8a5lSm4rjYSOq8f/AKqrSOwJ83Lb"
    "f4uf1oA960Lx3p+t2TncYriJQZFKnC++fTNdPBcpcwRzRnKyKGH418x2moTWkha2mYAggrnqPT3r"
    "0vwB4ze2tGtr1HEQ/wBQoySzf3V798/jSA9Y7UVXt7qOZcq4LDqB2qfPemAtFFFABRRRQAUUUUAJ"
    "RS0UAFFFFABRRRQAtFFFACUGlpDQAhIAySAB3NeTfEjxxHqBfQtMl3QhsTzochv9ke1db8R9dk0b"
    "wzIsEgSe5/doc84PXH4V4M0nlx7yCGfjNAFjAiUqp92JNQNKryqF4A+UFv8AAU0SKLZVxl25+nvT"
    "BuRQwyPfHSgCQtLG20lSQey02aZmJG08cHt+VN3uMnBYnue9LvVxuCEH1LYoAN7KvzAEd84p5RsD"
    "btTP944pgwBh1APrilxs4Eq4I5wM0APV1BKuxPoBzj8aRQI23OufdT1/ConfdgGPIA+8lRkkH5Cx"
    "X0agCYjL8H92egHVf8amjeMkxSjejL8kmOh9KoeWcEhse1GXA2k5pXAfOm2QEL/9erNvcXaOv2eR"
    "1ZT1zj9aqmYsRvOQeD/jSqUYgPIVx09qYHpXgbxDf2c6wC5juVlbL7mwQT29/wBPrXr8E/nxhwjK"
    "D2YYIr5bjmlt5EuI3ZXVs78d69z+H/iWfWbFkuolDpj5om4PHXFIDtxRSA5FLTAKKKKACiiigAoo"
    "ooAKKKKACiiigAooNFAC0hNFQ3kphs5pQQCqE5PbigDxH4o60dU8RywI+bezXylweN3Vj/SuFbPl"
    "Anrjgegq9qUxub+Z5GJLyu5J6nnjNUJGAJwcnoPpQAqEcBh1OW+npTxI0h3ORhTwKhB2qABkk5zV"
    "3TtOlu224I3d/ak2khxi5OyIkIkPGcfWrUdgzHJ6etdRp/h62jCZGW962H8MxSjcoKkjBGeDXO66"
    "Z1rDO12efix38RqcepqaHS/N+UKDjse9d3H4cXZhgAM9AOtaFvokCYJUelS69tilhr7nB2/hmU5L"
    "Lg9cDtUz+HU6EBR9K9BFnGnRAT246VC9gznaMD8Kz9q2a+wikedXWki3jZVQlzjH1rNmtZFJDr8m"
    "cZxXpdxo8aku+FOOD1Nc/faeS+1ANvOSetaKoZSonEG1ZyyAEkDIxVba0bjnn1rsF0zyImIyRzXM"
    "XkOycJgg5xW0J8xzVIcpH5jOu0njgGvQvhZqQi1MW+7ZI/3iGwGWuBeEQuDj5SMmtXwxLNaeILOW"
    "GYxMsoG8dgfX2rVmR9Kp0p2ajgJMKFgAcDgVJQAUUZooAKKKSgBaKSgUALSUUUALRSUvagAooooA"
    "DVXUs/2dPtQSN5Zwp6E4q0ajmXzIXTGdykUAfLs5bzJWYfMSS3tzVMRlugOf5Vq6vEYdXu7fIO2d"
    "xkdDz/KqSkmXA6LQBrado8bohkbLnkj0rorHT0tkVUHOcms7SRvAYDGBya3oyBXFUk2z0aMUlcvW"
    "gCyLn1zW5bspGT09awbYMzA4zjpWxDBIyA81hex07lliN/8AhSKB0waaIWXrUoAA5/KpbuMQhVHO"
    "cmm/KvOaVssaiaB2ORmmmKxFcyAqc1jXShj8oFbM1o+zOKyrmJ1HINVe4jLnjXyyCBjFclqkKGU8"
    "EAdK7KQBgR61zWsxGNCxTO05rei7M5a6vHQwpFDRsAeBgirfhySZNds3jQSOsq4RhkP2x+PSqwYS"
    "QttHHFanhK28/wATWEe4xlp1y4GSpB/xrsOA+jYCDBGQpUFQQD2qWmrwoB606gAooo4oAKSiigAo"
    "oooAKKKSgBaKKKACiiigAoIypHqKKKAPnv4gWi2PjK+jjUKpIKgDoCBXO20Dz3qQJ1Y4r0H4yWRi"
    "8QWd0F2rcQ7SR3Kn/wCvXK+FbcS6hNORkRjH4mpm7IqCvJI3rW0W2iWNeijH41djkt4XVZXCse1U"
    "tSknt0VYkO9z19BVFNK1CR/N++SPXOK5eW+7O1za0ijtbW7sEwTKi/U4rXg1CybhZ4j9GFeXXGja"
    "pH87AOvoDyKpRG8gmGzKqp5BNHs49w9rPqj2nMMg7HNBhjPQYrgtK1iaFUXzWJOOGOe/Surivi8W"
    "5iefasZKxvB3NDy0Bz2pslzawjLOoxjNZd/fyJD+79OeeRXH6vqM7IF3NvPBOecZ4/nTirinKx2d"
    "z4i01RgzpzxWNd69YuCI2EnpiuDNrc3M+1GBGcjnpW1ZeGbnAeW5UE88DmtuSHUw56j2RordQXWQ"
    "P3bg8BuM1Xv7RLq1eMj5iKhu/D0pJZLht/rmrWniZofKn5kj4J9qmy3RSb2kjgkja3uZYGH3cg5r"
    "ufhfYpc+LFcnIhhaQcZGenNcx4htvs+ssQMB0BNeh/Bm0Df2jesvzKVjB/DJ/pXXF3RwyVnY9T+t"
    "FAoOaokKWkooAKKKKACkoooAKKKKAClpKKAFooozQAU13WNGkdgqKMkk8AU7Nc946neDwpciNyjy"
    "EKCPr/8AWpSdlcqMeaSRxvxUvNL1rSIZrS8RriykyUIKllOAcZ69q5PwbFlLtvUrWsNPN7pDxXYM"
    "gAxv7j0zVPwpELeC9GclZQn5Cuf2nNBnU6Ps6iNO6gi+0ec4yFHFZ82u+W7LEUhjTgyv0+gHetq7"
    "tTNa/J1rn00kQajHcyASlDkK/IrGLT3N2mthZvEUSW829L2UwhWdsKgUE4HB5Ociqc4jmcyRtPFh"
    "yhW4UY3em4cVo+INItNZuftqP9nlKgOpG4MR0Iq/psltZ+Hxo8ECy72LSvIm4sfYcYrX3LaGSVRv"
    "Uw7cSpMAVIrt9LhNza5L7WXsawzaC3jWBecHcePu+1b2jjZGxP5VzVGdVOJFriiBNqvuyOa4q6jm"
    "kYnoo5JJwAK7bWo94DAVhtbrdxiB14Q5K4Hze9OmxVImGrw6dBHM0E0xl3bJXfyoyVGTgnrU0Guv"
    "fBIrexmDGPzCYLjzCq57r6+1bmsyRarpcemXcOBCcxSKgDKf5Yqpotnb6Akktt+8uJV2b5QPlHsB"
    "/nium8LanNy1E9Cna6xI0oXzRNH64wyn0IrZhKMfMA6jFZcWjLc3sly2S7nJOMZrcjtvKgCnqtYS"
    "aT0Nkm1qcd4xTZfwvjgwnJrsfh/4hi0HQI4BZSSJI5klmZwoyfQVz/iS3We/05XGUkco30rV1bTH"
    "TTER18tduVjB4UY4zW7qcsVYwhRU5u565bXEd3bR3ELbo5FDKfapeawfBMhfwraAnlAV/Wt7Nbxd"
    "0mck48smgozRRVEhRSUUAFFBpKAFpKTNGaAFzS0gPaigBaKKKACue8dWz3PhuTZ/A4Y/SuhqC+gF"
    "1YzwEZ3xkfjjipmrxaLpy5ZqR5zbXSWenGQoGEgwV9RisDw6F+yXJH8Vy55/Cr16MW8MZbagyp9j"
    "mqmlhIJr6Bfuxzkj8QK4afVHp1t4s6G0USEAnA6VO2lRzHDLkVXtXCqrCtiCcEDjg1k9y0tDP/sa"
    "0jTlMfWmrYxx58qMDjqBWqYTI3QUTxeXCegFVdjskc3IqK5PofzrU0uPKE461mYaW5O1CUB4PY10"
    "Wl2zmLcFxgc1DRSdjP1OLDBqowwxvLz+Fbmq2rooYjrWDF5kd0hZcKTjNFrBe5eaxUgeYgIPfFPj"
    "023c/cH0rQiQOvYmnrCynIHSquybIpDTkT7qAD2qldRqikHtW5PN8mMAY9KxLxlYsCeDzSW4nsct"
    "rysHsJE5ZLgEVuzXa32mPI/zOow34jFZl40f9o2Cvjb5hZs+gU1btF8yJwqkCZ1RB681rPoiKNkp"
    "M9A8JWrWnh23RurZatmo4IhDbxxKMBFCj8BUld0VZJHlzlzSbEpaSiqJCikPSkJoAM0ZpKKADNFJ"
    "RQAuaXJptLQAuaWmilzigB1ApM0tAHm+t2JtNantZEBglbeMjseQR/KuZt0+xa9dW/nCVZVDqa9H"
    "8Y2bOILpV+UAo7AdPTNeeavEtnrFlIJMvIrK38/8a42uWo0d/M5UlLsbNvJjAbtWpZyfKOeaw45A"
    "z5BHSr1nMwk2k8Y7isJLU6YvQ6OFlKkmqWoys6GMdO5pYZlx97moZnWUEZ68UrlGLqHiTTtJjSJl"
    "keQjgRpurQ0XxPb3VrvWUqp6qwKn8jWJewWtvdGcyGORe2etOjjg1Ilnbyz0Ur3rRRTRm52Zpa/4"
    "phtYQzM8oH8Ma7iKr2HiGw1W2ZI0kSQdVkXaarMkGl58tt8p5O7HSpLG1tpJzdM5aQ9ct0ocUgUm"
    "3udFp91tXYwz6Gr5lCx5IxWbbsiCnS3AxtBrNs0sJcT8k54rInk3OSTU9zJkEZrJu5ying5PApxV"
    "2TN2RULQXXiGJJsmOFGIXOMmuq8O2JvddjkYfuYPnC9hjoPzrldFiEuq3TzRu0YVUD7c4PWvSvC2"
    "mSWcMtxKhTzcBFbrtHc10KN6iOVy5aTd9zfoopDXWcItJ2opCaADtSUUUAFJRSUALRSUUgFzS5po"
    "pc0ALS02lpgOBpRTQeaWgAdFkQo6hlYYIIyDXG+O9Es4PDj3NnaRRSRSqxZV5xnHWuyBqrq1mNQ0"
    "m6syM+dEyj644pWHdnkUMxEYmAyCABitOKUMoKtzWHp7lQYJGBZWZT9QcVoWk43bAMH17Vw1I6no"
    "0paF67v/ACFPzD86of2vdTsoiUA9RjvRexkvvLDGOnrWRcf2ukpe2SMIeOvIFEIqwVJO5qXNnFNO"
    "sl1cjdj5lHJzWhANPRB5fmRMOAzj/CsO00m6nGWvE8xvY/1rYk8MX6xg/bF3AcAr/wDXrTl7sqCb"
    "1SHTx2M0TBmklJ6uoAxVNYIgzC3uRuPAVvlP51cTwxqDLzdDOOcJ/wDXrIvNGliGftg3A/3eaOXz"
    "HJNdC6moXdplJCWKng1bg1DznyDnjr61z1vDqofzLiRGi6AdzWjYjEh+UADpUTirEQk7mnNNnrxW"
    "fcks28/dB7+lSXEpZvk5x2qlqU5itmVPmLfKopQWoVJKzO/+HNr5WhzXJbcbmcn8BwK62s/QLD+z"
    "dCs7MgBoolDY9e9aFd55oUhNFJQAZpCaKSgAzRmikoAWkoooAKKSikAtFFHWmAUtJRQA6lFNpaAH"
    "d6Wmg06gDyLxxpLaJ4ka4ijK2l98ysBwr/xD+tZ8dxnacjIHavQfiRaC68M9PnSZSreh5ryKzuJV"
    "lZJQVYHkEdKwqRudFKVkdIZVlK57VYYIyfKB9DWOs542njuQelXogzAFSef1rnaaOuMkxZLn7Owf"
    "b09qR/GX2chGtnbB42nNaUVgLmP5ucdeKk/4RuzlAYruf2NCkupVpL4TJj8YrPkCCVd397gU9bo3"
    "Lkspx1A7VrDw5ZQgAJnsOc02bTBCuUIxihyXQfvPdlVSvlnOKpSkRudp61O8ZGQTxWfczqpK55Hf"
    "NJK5MpWEe6ETAnvxWl4M0xte8Qh3BNranzH4yM5+Ufnz+FcneXLSPsj5c8AeteqfC20+yaLdBuZG"
    "mBdvXiuqEbM4qkm0dvRRSVsYAaaaU0lABSGlpKAEooooASlpKDQAUUgNLSAKWmilpgLRSUtAC0tJ"
    "RQA4UoNNzSg0AYPjj/kWZfaRD+tePalZeb+/iO2Veh9fY17H41GfC9z7Mn/oQryxlDDBXPsawqO0"
    "rnTSV4tHMrqE0MmGXayn5lNdLpmrRSwgDAI64rN1PS/OQuoznoccg1gSC8sSvBCjoR3otGaC8qbP"
    "RLTWOGBJyD+QFWodawwXI/8Ar150utMCMEg/xEHrViPXmC4Y5IqHSLVc9BXXfmCPtwT37YrPufEI"
    "cuQQBuxgniuLk11ypBOMjtVNtULHPbOfrTVITrnY3mpKlqXZgDyRXLzanJNKQAWLdAPSqYlvNQYg"
    "bioH4CtvStHEYDsMu36CqtGCIvKoyTS7AxMZZDudhx/sivVvh2f+Jddj0lH8q4PyljGFHbk13Hw7"
    "f/Rr1P8AaQ/oamEryLqR5YWOyNJS0hrpOQSkpaSgApKKM0AFJRRmgA70hNGeaQnNACUopKBSAdQK"
    "Q0opgLQKSloAWlqKaeG2haWeVIo15LOcAVw2u/EyCGR7fR41mK8NcyfdB/2R3ppN7Cbsd971yXiv"
    "4hWXh2RbO1hN/fvwsMbcKfc/0rzO68UarfzNLd388mSdq7tqgewHFRaVtnv5rhvmdUABPbOc05rk"
    "jzMqC55WOtv/ABVq2s6eYtQSCEMwbyYc4H1J61kqm9cdMU09BUsYx9a4Zyvqd1OPLoIYtoJ68YI9"
    "az7qyjkUkKCfStxYw+AT9Kr3FuQ3K496zjKxtKN0cjdaSoJKjAHQ1Qk06VeUJI+ldi0QYEOOtUni"
    "8s5C8VsqjOZ0kc1HplxJknIAq3a6QrMMkZrdV4pQFEeCO+eKnhtVGG2An6Ue0YKkira2Cx4AQAet"
    "a8MZVcbeSOTjrSRREuMCrpj2pk8D1rGUrm8YWKrJgcVY0vWr/SWmNhKkbuAPnTcpx6imTD5eKpHh"
    "hjvVQlZ3JqRurG7afFm8tr5LTWdJRS3/AC1hYgN7jPFei2N/banZpd2kokicZBHb2Poa8T1eFJ9L"
    "kLr80Y3KfQiq1jrd9p+Gs72a3Y90bgn3HQ13Uv3iZwVI8jPfKK850L4mhEWLWkLjOPtES8j/AHl/"
    "wr0C2ure9gWe1mSaJuQ6NkGm00QnclNJmiikMQmjNBpBQAGkpTSUAFFFFABS1FcXMFpEZbiZIkHV"
    "nbArida+JMURMGjwiZ/+e0uQo+g7/jTUW9hNpHcSSxwRmWWRY0XqzHAFcT4k+Jdrp4aDSUW5m6ea"
    "/wBwfQdTXBaz4h1DU2Jubt5nHboq/QdKxEUsdzc4P51qqfclyNTVde1PWH36hePKxGQnRV+gFZgk"
    "zCcdm601jlyT1PWlAPlEdRWlibjAxHBOcHFaOhThL/Y/AlG38e1ZpUZBPGeKFdo5QwO0jvUThzRa"
    "LhLlkmdrJEd3pT0G05PSk026TUrMSA/vFGHX3q00PyjjivIldOzPWVnqhEycYNT43JzyO9Vh8uOO"
    "lWI3J4rM0RA9srNxTW05mXG3g1YkXGCOvtQs8kWMHNO7FZdSoumFT9wY+lTLaFFqd7+QrjGajR2c"
    "5bIB70XY7R6E0McaZ7mmzFmGCaXcQO9Qu5Y0gZCyk8ZqFoTkGryxdyOfWneUFjLtgBeTnsKpOxNj"
    "D11xBppToZSB+HeuaMmR7Z4q3rmofbb4+Wf3S/Kn09aoqp6V62HpuENd2eVXmpz0JoZDySeCDn3q"
    "9pmu6ho1x51hcPEc/MqnhvqOhrPXgNR2Fb2Mbnqej/E+3kjRdVg2E8edCMj8V7V2dhqdlqcQlsrq"
    "OdTz8jcj8K+eYpNrEcEdwauWt7PZyh7aaSPHIKMQR+NZumuhSkfQZpK8y0b4i31vtS9UXkPQn7sq"
    "/wBDXeaVr2m6zFvsrlWbvG3Dr9RWTi0Unc0aKKQ1IytfanZaZF5t7cpCvYMeT9B1NcdrPxE2Ax6Z"
    "EF/6azDn8F/xrz+81ae5laSSR5HPV3Ysaz3mLHcxzmt400tzNyNbU9ZvdVnMt1cPJ/vN/Ssxp8Aq"
    "tQ7yTwc0055FaokMZOT0pSccd6QEmgnPTPNACEZJ9KXt0o6CjnFAAMc5+lMK54pxGODThhh1oAm0"
    "3UZdNnWWPnHBU9GFd/p11a6vZmW2Yb/4k7qa84detSWN7c6dOs9tIyMOpX+vrXLXw6qarc6aNd09"
    "HsehTWrBQ2DUEYAfk4qPSvGVjegQ6gggkbjzB9w/4VqyWUcq+bCySIeQVORXmThKDtJHpwnGavFl"
    "NxkcUwEDOR0q+lplecgikewJ5IBrO5pYo5Ur0H406MjkAYq0NPOcletSrY4Tp09aVw5Sg4+XAp9t"
    "alhk/p1qyLIvJyOPX0qK817S9HQq0gmlHSOM5P4+lXFOTtFEyajrJlgwrChkf5VUZJPYVxniDXxd"
    "E2tqSIc/M/8Ae/8ArVX1rxHeau2xj5UAPESdPx9ayMZ59e9ejQwvL709zza2J5vdjsIBuOT+dPAw"
    "pPIpMYwT+VKfmzg4zXccYmeOaUHijGFwaFGBzQAmB0FKGINBGQcUEZoAeCw+YE/nVuC8ZJFkDFXX"
    "o6nBqjk0oPvRYLneaL8QdQssRXpF5CO7HDgfX/Gu70vxPpWrqoguAkrf8spDhs+3rXhIcjvU8F28"
    "R4JFZuCZSkyBjk9aYccUueexpD6VoQHfgYoPSkzjk0uTimAgPal7c9KQjBHHWl9c0AOIpCOOKOv4"
    "0MSKAGc96cPYUv4UdhikMOTwaQoRz1FBBY/Sl3HNADBirFrf3ti261uJIj6K3H5VEcHt+IpjDn5c"
    "H9KTSejGm1sdJa+OdRhAW4iinA7kbT+YrUi+IFqeZdPkzj+GQH+Yrhc/3gR7kcUFQ38Vc8sLSl0N"
    "1iaq6nfP8Q7HZ8thPntlwKzrrx/NLkW9jHGOxdix/pXIYGeeT9aUEdBz7CksJSXQbxVV9TVu9f1S"
    "+DLLcuEP8CfKv6VnE453A0gyeSuB704ADnGa6IxUVZIwlJyd2xAC3HqKeRt70dMY/SkPQ5HNWSHJ"
    "4J4pNuD1pwGMCjNACMM9KXHHWgDik6GgQvejHoeKQkA4xQD1AoAQ8N9KWmjJen/0oASgcgUc9aMc"
    "AA0gP//Z"
)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB per request is plenty

# ---------------------------------------------------------------------------
# Pages (single-file demo, so the HTML lives here)
# ---------------------------------------------------------------------------

INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Face Verification Demo - NADRA Photo vs Live Photo</title>
<style>
  body { font-family: Arial, sans-serif; background:#f4f6f8; margin:0; }
  .wrap { max-width: 860px; margin: 24px auto; background:#fff; padding:24px 28px;
          border-radius:10px; box-shadow:0 2px 10px rgba(0,0,0,.08); }
  h1 { font-size: 22px; margin: 0 0 4px; }
  .sub { color:#555; margin: 0 0 18px; }
  .cols { display:flex; gap:20px; flex-wrap:wrap; }
  .card { flex:1 1 320px; border:1px solid #ddd; border-radius:8px; padding:16px; }
  .card h2 { font-size:16px; margin:0 0 10px; }
  video, img.preview { width:100%; border-radius:6px; background:#111; }
  img.preview { background:none; border:1px solid #ccc; }
  button, .btn { background:#0b6e4f; color:#fff; border:0; padding:10px 16px;
                 border-radius:6px; cursor:pointer; font-size:15px; }
  button.secondary { background:#555; }
  .verify { display:block; width:100%; margin-top:20px; font-size:17px; padding:13px; }
  .error { background:#fdecea; color:#8a1f1f; border:1px solid #f5c6c0;
           padding:12px 14px; border-radius:8px; margin-bottom:16px; }
  .note { color:#666; font-size:13px; margin-top:14px; }
  input[type=file] { margin: 8px 0; }
</style>
</head>
<body>
<div class="wrap">
  <h1>Face Verification Demo</h1>
  <p class="sub">NADRA record photo vs live photo &mdash; the activation check
     from the Blockchain Based Voting System.</p>

  {% if error %}
  <div class="error">{{ error }}</div>
  {% endif %}

  <form method="post" action="/verify" enctype="multipart/form-data">
    <div class="cols">
      <div class="card">
        <h2>A &mdash; NADRA Record Photo</h2>
        <p>The photo stored in the citizen's NADRA record.</p>
        <input type="file" name="nadra_photo" accept="image/*">
      </div>

      <div class="card">
        <h2>B &mdash; Live Photo</h2>
        <p>Option 1: capture from the webcam.</p>
        <video id="cam" autoplay playsinline style="display:none"></video>
        <img id="shot" class="preview" alt="" style="display:none">
        <p>
          <button type="button" class="secondary" id="startCam">Start Camera</button>
          <button type="button" class="secondary" id="snap" disabled>Capture Photo</button>
        </p>
        <input type="hidden" name="live_photo_data" id="live_photo_data">
        <p>Option 2: or upload a photo file instead.</p>
        <input type="file" name="live_photo_file" accept="image/*">
      </div>
    </div>

    <button type="submit" class="verify">Verify Face</button>
  </form>

  <p class="note">Privacy: both photos are processed on this computer only and
     are deleted right after the check. Nothing leaves this machine.<br>
     Note: the first verification downloads the ArcFace model once
     (about 137&nbsp;MB) and can take a little while; after that it works offline.</p>
  <p class="note"><b>Build: ArcFace + YuNet, diagnostic version (31 Oct).</b>
     Agar ye line nazar na aye to purani app.py chal rahi hai - start.bat
     wali window band karke dobara chalayein.</p>
</div>

<script>
  const video = document.getElementById('cam');
  const shot  = document.getElementById('shot');
  const snap  = document.getElementById('snap');
  const dataField = document.getElementById('live_photo_data');

  document.getElementById('startCam').addEventListener('click', async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ video: true });
      video.srcObject = stream;
      video.style.display = 'block';
      video.addEventListener('playing', () => { snap.disabled = false; }, { once: true });
    } catch (e) {
      alert('Camera nahi khul saki. Neeche file upload wala option use karein.');
    }
  });

  snap.addEventListener('click', () => {
    if (!video.videoWidth) {
      alert('Camera abhi tayyar nahi - 2 second ruk kar dobara Capture dabayein.');
      return;
    }
    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext('2d').drawImage(video, 0, 0);
    const url = canvas.toDataURL('image/jpeg', 0.92);
    dataField.value = url;
    shot.src = url;
    shot.style.display = 'block';
  });
</script>
</body>
</html>
"""

RESULT_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Face Verification Result</title>
<style>
  body { font-family: Arial, sans-serif; background:#f4f6f8; margin:0; }
  .wrap { max-width: 640px; margin: 40px auto; background:#fff; padding:28px;
          border-radius:10px; box-shadow:0 2px 10px rgba(0,0,0,.08); text-align:center; }
  .big { font-size: 30px; font-weight: bold; margin: 10px 0 18px; }
  .ok  { color:#0b6e4f; }
  .bad { color:#b3261e; }
  table { margin: 0 auto; border-collapse: collapse; text-align:left; }
  td { padding: 6px 14px; border-bottom: 1px solid #eee; }
  td:first-child { color:#555; }
  a.btn { display:inline-block; margin-top:22px; background:#0b6e4f; color:#fff;
          padding:10px 18px; border-radius:6px; text-decoration:none; }
  .explain { color:#555; font-size:14px; margin-top:14px; }
</style>
</head>
<body>
<div class="wrap">
  {% if verified %}
    <div class="big ok">&#10003; MATCH &mdash; same person</div>
    <p>The live photo matches the NADRA record photo. Activation can proceed.</p>
  {% else %}
    <div class="big bad">&#10007; NO MATCH</div>
    <p>The live photo does <b>not</b> match the NADRA record photo.
       Activation would be stopped here.</p>
  {% endif %}

  <table>
    <tr><td>Model</td><td>{{ model }}</td></tr>
    <tr><td>Detector</td><td>{{ detector }}</td></tr>
    <tr><td>Measured distance</td><td>{{ distance }}</td></tr>
    <tr><td>Match threshold</td><td>{{ threshold }}</td></tr>
    <tr><td>Result</td><td>{{ "distance &le; threshold &rarr; MATCH" if verified
                             else "distance &gt; threshold &rarr; NO MATCH" }}</td></tr>
  </table>

  <p class="explain">How it works: the model turns each face into a list of
     numbers (an embedding). The <i>distance</i> between the two lists is small
     when both photos show the same person. If the distance is at or below the
     <i>threshold</i>, the faces are declared a match.</p>

  <a class="btn" href="/">Try Again</a>
</div>
</body>
</html>
"""

# ---------------------------------------------------------------------------
# Verification (DeepFace)
# ---------------------------------------------------------------------------


def _detect_face(path):
    """Return the name of the first detector that finds a face in the
    photo, or None. Used as a pre-check so the error page can say WHICH
    photo failed instead of one vague message for both."""
    from deepface import DeepFace

    for backend in DETECTOR_BACKENDS:
        try:
            faces = DeepFace.extract_faces(
                path, detector_backend=backend, enforce_detection=True)
            if faces:
                return backend
        except Exception:
            continue
    return None


def run_verification(path_a, path_b):
    """Compare two face photos with DeepFace and return its result dict.

    The DeepFace import is LAZY (here, not at the top of the file) so the
    app starts instantly; only the first verification pays the cost of
    loading DeepFace and its model. Note: the very first call downloads
    the ArcFace weights once (about 137 MB) into ~/.deepface - every later
    run works offline.
    """
    from deepface import DeepFace

    no_face_error = None
    for backend in DETECTOR_BACKENDS:
        try:
            result = DeepFace.verify(
                img1_path=path_a,
                img2_path=path_b,
                model_name=MODEL_NAME,
                detector_backend=backend,
                enforce_detection=True,
            )
            result["_detector"] = backend
            # Decide with the calibrated threshold (see MATCH_THRESHOLD),
            # not the library default carried in result["verified"].
            result["verified"] = float(result["distance"]) <= MATCH_THRESHOLD
            result["threshold"] = MATCH_THRESHOLD
            return result
        except ValueError as exc:
            # This detector found no face - try the next one before
            # giving up (the caller turns the last ValueError into the
            # friendly "chehra saaf nazar nahi aya" message).
            no_face_error = exc
        except Exception:
            # Detector unavailable (missing model/package) - fall
            # through to the next backend.
            continue
    if no_face_error is not None:
        raise no_face_error
    raise RuntimeError("no face detector available")


def _normalize_photo(path):
    """Straighten and standardize a saved photo before verification.

    Phone photos are often stored sideways with an EXIF orientation tag:
    browsers display them upright, but face detectors read the raw pixels
    and see a sideways face - the first version of this demo failed on
    exactly such photos. exif_transpose applies the tag to the pixels;
    the photo is also converted to RGB and capped at 1600 px on the long
    side. A file that is not a readable image is left untouched; the
    verification error path handles it.
    """
    try:
        from PIL import Image, ImageOps

        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((1600, 1600))
            img.save(path, "JPEG", quality=92)
    except Exception:
        pass


def _save_upload(file_storage):
    """Save an uploaded file into uploads/ and return its path."""
    name = secure_filename(file_storage.filename or "photo.jpg")
    if not name:
        name = "photo.jpg"
    path = os.path.join(UPLOAD_DIR, f"{uuid.uuid4().hex}_{name}")
    file_storage.save(path)
    _normalize_photo(path)
    return path


def _save_data_url(data_url):
    """Decode a base64 image data URL into uploads/ and return its path."""
    header, _, payload = data_url.partition(",")
    if not payload or "base64" not in header:
        raise ValueError("bad data url")
    raw = base64.b64decode(payload)
    path = os.path.join(UPLOAD_DIR, f"{uuid.uuid4().hex}_live.jpg")
    with open(path, "wb") as fh:
        fh.write(raw)
    _normalize_photo(path)
    return path


NO_FACE_MSG = ("Chehra saaf nazar nahi aya — roshni me seedha camera ki "
               "taraf dekhein aur dobara koshish karein.")
MISSING_MSG = ("Dono photos zaroor dein — ek NADRA record photo aur ek "
               "live photo (camera capture ya file upload).")
GENERIC_MSG = ("Verification nahi ho saki — dobara koshish karein. "
               "(Pehli dafa model download hota hai, is liye internet "
               "on rakhein.)")


@app.route("/")
def index():
    return render_template_string(INDEX_HTML, error=None)


@app.route("/verify", methods=["POST"])
def verify():
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    saved = []
    try:
        # --- Photo A: NADRA record photo (file upload) ---
        nadra = request.files.get("nadra_photo")
        if nadra is None or not nadra.filename:
            return render_template_string(INDEX_HTML, error=MISSING_MSG)
        path_a = _save_upload(nadra)
        saved.append(path_a)

        # --- Photo B: live photo (file upload OR webcam capture) ---
        live_file = request.files.get("live_photo_file")
        live_data = (request.form.get("live_photo_data") or "").strip()
        if live_file is not None and live_file.filename:
            path_b = _save_upload(live_file)
        elif live_data:
            try:
                path_b = _save_data_url(live_data)
            except Exception:
                return render_template_string(
                    INDEX_HTML,
                    error="Live photo theek se nahi mili — Start Camera ke "
                          "baad 2 second ruk kar Capture dabayein, ya file "
                          "upload kar dein.")
        else:
            return render_template_string(INDEX_HTML, error=MISSING_MSG)
        saved.append(path_b)

        # --- Pre-check: a face must be detectable in BOTH photos, and
        # the message names the failing photo (the first failure report
        # was undebuggable because the old message did not say which
        # photo or which detector failed). ---
        det_a = _detect_face(path_a)
        det_b = _detect_face(path_b)
        if det_a is None or det_b is None:
            bad = []
            if det_a is None:
                bad.append("Photo A (NADRA record wali)")
            if det_b is None:
                bad.append("Photo B (live wali)")
            return render_template_string(
                INDEX_HTML,
                error=NO_FACE_MSG + " [Detail: " + " aur ".join(bad) +
                      " me chehra nahi mila]")

        # --- Compare the two faces ---
        try:
            result = run_verification(path_a, path_b)
        except ValueError:
            # DeepFace raises ValueError when it cannot detect a face in
            # one of the photos (with enforce_detection=True).
            return render_template_string(INDEX_HTML, error=NO_FACE_MSG)
        except Exception:
            # e.g. model download blocked, unreadable image file, ...
            return render_template_string(INDEX_HTML, error=GENERIC_MSG)

        return render_template_string(
            RESULT_HTML,
            verified=bool(result.get("verified")),
            model=result.get("model", MODEL_NAME),
            detector=result.get("_detector", ""),
            distance=f"{float(result.get('distance', 0)):.4f}",
            threshold=f"{float(result.get('threshold', 0)):.4f}",
        )
    finally:
        # Privacy by design: the uploaded photos are deleted as soon as
        # the verification is over - nothing is kept on disk.
        for path in saved:
            try:
                os.remove(path)
            except OSError:
                pass


if __name__ == "__main__":
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    # Startup self-check: prove face detection works on THIS machine
    # (the YuNet model downloads here, once, instead of ambushing the
    # first verification).
    try:
        _test_path = os.path.join(UPLOAD_DIR, "_selftest.jpg")
        with open(_test_path, "wb") as fh:
            fh.write(base64.b64decode(SELFTEST_JPEG_B64))
        _det = _detect_face(_test_path)
        os.remove(_test_path)
        print("SELF-CHECK: chehra-dhoondne wala hissa " +
              (f"OK hai (detector: {_det})" if _det else
               "FAIL hai - koi detector kaam nahi kar raha; internet on "
               "karke dobara chalayein (model download hota hai)"))
    except Exception as exc:  # never block startup on the self-check
        print(f"SELF-CHECK: skip ho gaya ({exc})")
    # threaded=True so one slow verification does not block the page.
    app.run(host="127.0.0.1", port=5002, threaded=True)
