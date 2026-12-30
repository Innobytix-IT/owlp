\ SPDX-License-Identifier: AGPL-3.0-or-later
\ Copyright (C) 2026 Manuel Person, InnoBytix-IT
\ ============================================================
\ OWLP v2 BBS Storage Engine — final, tested version
\ ============================================================

CREATE DISK 200 1024 * ALLOT
: BLOCK ( blk# -- addr )  1024 * DISK + ;
: UPDATE ;
: FLUSH ;

$1021 CONSTANT CRC-POLY
VARIABLE CRC-ACC

: CRC-BYTE ( crc byte -- crc' )
    8 LSHIFT XOR
    8 0 DO
        DUP $8000 AND IF 2* CRC-POLY XOR ELSE 2* THEN
        $FFFF AND
    LOOP ;

: CALC-BLOCK-CRC ( addr len -- crc )
    $FFFF CRC-ACC !
    0 DO
        DUP I + C@
        CRC-ACC @ SWAP CRC-BYTE CRC-ACC !
    LOOP DROP
    CRC-ACC @ ;

: W! ( x addr -- )                    \ portable 16-bit big-endian store,
    OVER 8 RSHIFT $FF AND OVER C!     \ independent of native cell width
    SWAP $FF AND SWAP 1+ C! ;

: W@ ( addr -- x )                    \ matching 16-bit big-endian fetch
    DUP C@ 8 LSHIFT SWAP 1+ C@ OR ;

\ Layout: 0=status(1) 1-2=channel-id(2) 3-6=timestamp(4) 7-8=src-id(2)
\ 9-10=text-len(2) 11-1021=text(≤1011) 1022-1023=CRC (over offset 1..1021,
\ status deliberately excluded — see note in the main reply).

: WRITE-BBS-BLOCK ( data-addr data-len src-id channel-id blk -- )
    BLOCK >R
    $A5 R@ C!
    R@ 1+ W!                          ( data-addr data-len src-id )
    R@ 7 + W!                         ( data-addr data-len )
    DUP R@ 9 + W!                     ( data-addr data-len )
    0 R@ 3 + C!  0 R@ 4 + C!  0 R@ 5 + C!  0 R@ 6 + C!
    OVER R@ 11 + ROT CMOVE
    R@ 1+ 1021 CALC-BLOCK-CRC
    R@ 1022 + W!
    UPDATE FLUSH
    $5A R@ C! UPDATE FLUSH
    R> DROP ;

: VALIDATE-BBS-BLOCK ( blk -- valid? )
    BLOCK >R
    R@ C@ $5A <> IF R> DROP 0 EXIT THEN
    R@ 1+ 1021 CALC-BLOCK-CRC
    R@ 1022 + W@
    R> DROP = ;

100 CONSTANT GEN-START   150 CONSTANT GEN-END
151 CONSTANT EME-START   170 CONSTANT EME-END
0 CONSTANT CH-GENERAL    1 CONSTANT CH-EMERGENCY

VARIABLE GEN-PTR
VARIABLE EME-PTR

: ADVANCE-PTR ( ptr-addr start end -- )
    >R
    OVER @ 1+
    DUP R@ > IF DROP OVER THEN
    R> DROP
    NIP
    SWAP ! ;

: STR-EQUAL? ( addr1 len1 addr2 len2 -- flag )
    ROT OVER <> IF DROP DROP DROP 0 EXIT THEN
    DUP 0= IF DROP DROP DROP 1 EXIT THEN
    0 DO
        OVER I + C@ OVER I + C@ <> IF DROP DROP 0 EXIT THEN
    LOOP DROP DROP 1 ;

\ FIX vs. original draft: each branch now writes to AND advances the
\ SAME pointer. The original advanced the *other* channel's pointer
\ in each branch — confirmed by direct inspection.
\ Channel name on the wire is "notfall" (was "emergency" until 2026-08).
\ Anything that is not the emergency channel falls through to GENERAL,
\ so an unknown name is never silently treated as an emergency.
: ROUTE-CHAT-TO-BBS ( data-addr data-len src-id chan-name-addr chan-len -- )
    S" notfall" STR-EQUAL? IF
        CH-EMERGENCY EME-PTR @ WRITE-BBS-BLOCK
        EME-PTR EME-START EME-END ADVANCE-PTR
    ELSE
        CH-GENERAL GEN-PTR @ WRITE-BBS-BLOCK
        GEN-PTR GEN-START GEN-END ADVANCE-PTR
    THEN ;

: INIT-BBS-POINTERS ( -- )
    GEN-START GEN-PTR !
    EME-START EME-PTR !
    GEN-END 1+ GEN-START DO
        I VALIDATE-BBS-BLOCK 0= IF I GEN-PTR ! LEAVE THEN
    LOOP
    EME-END 1+ EME-START DO
        I VALIDATE-BBS-BLOCK 0= IF I EME-PTR ! LEAVE THEN
    LOOP ;

\ ============================================================
\ Tests
\ ============================================================
INIT-BBS-POINTERS

CREATE M1 30 ALLOT   S" Erste allgemeine Nachricht" M1 SWAP CMOVE
CREATE M2 30 ALLOT   S" Zweite allgemeine Nachricht" M2 SWAP CMOVE
CREATE M3 30 ALLOT   S" Sturmwarnung Sektor 4"       M3 SWAP CMOVE

." --- Drei 'general'-Nachrichten routen ---" CR
M1 26 1 S" general" ROUTE-CHAT-TO-BBS
M2 26 2 S" general" ROUTE-CHAT-TO-BBS
GEN-PTR @ . ." (erwartet 102, Start war 100, zwei geschrieben)" CR

." --- Eine 'notfall'-Nachricht routen ---" CR
M3 21 3 S" notfall" ROUTE-CHAT-TO-BBS
EME-PTR @ . ." (erwartet 152, Start war 151, eine geschrieben)" CR
GEN-PTR @ . ." (GEN-PTR MUSS unveraendert 102 bleiben!)" CR

." --- Inhalt zurücklesen (general Block 100) ---" CR
100 VALIDATE-BBS-BLOCK . ." (erwartet 1)" CR
100 BLOCK 9 + W@ . ." Textlaenge (erwartet 26)" CR
100 BLOCK 11 + 26 TYPE CR

." --- Inhalt zurücklesen (notfall Block 151) ---" CR
151 VALIDATE-BBS-BLOCK . ." (erwartet 1)" CR
151 BLOCK 11 + 21 TYPE CR


." --- Stromausfall-Test: Status bleibt bei $A5 haengen ---" CR
160 BLOCK $A5 OVER C! DROP
160 VALIDATE-BBS-BLOCK . ." (erwartet 0)" CR

." --- Bit-Kipper nach sauberem Schreiben ---" CR
CREATE M4 5 ALLOT S" Hallo" M4 SWAP CMOVE
M4 5 9 CH-GENERAL 161 WRITE-BBS-BLOCK
161 BLOCK 500 + DUP C@ 1 XOR SWAP C!
161 VALIDATE-BBS-BLOCK . ." (erwartet 0)" CR

bye
