/* Any Romance: say who your Sim likes: boys, girls, all or none. Flirt and Kiss only come up in chats with the
   people you like (docs/systems.md "Chats"). Until you choose, a male Sim likes girls and a female Sim boys.

   Two places to choose:
   - Create-a-Bod (a new game) gets a 5th row under Hair Color, used like the others: Up / Down to it, Left /
     Right (or CHOOSE and the turntable) to change it.
   - Options > Mods > Any Romance: tap one of four pictures, or R / L.

   The Create-a-Bod screen (docs/systems.md "Create-a-Bod's rows"): the panel is a background picture, each row a
   3-tile box with text on top; the lit box is one sprite that is moved from row to row. The game knows 5 rows
   (Name .. Hair Color). The 6th is ours: we copy a box's tiles one row down, write its label, move the sprite
   there and answer the input while it is selected. */
#include "game.h"
#include "mod.h"

#define npc_sex           GAME_FN(ADDR_npc_sex, int (*)(int person))
#define new_game_init     GAME_FN(ADDR_new_game_init, u32 (*)(u32, u32, u32, u32))
#define game_copy         GAME_FN(ADDR_game_copy, void *(*)(void *, const void *, unsigned))
#define cab_draw_row      GAME_FN(ADDR_cab_draw_row, void (*)(int row))
#define cab_input         GAME_FN(ADDR_cab_input, void (*)(void))
#define key_step          GAME_FN(ADDR_key_step, int (*)(u32 *v, u32 min, u32 max, int wrap, u16 keys))
#define pad_step          GAME_FN(ADDR_pad_step, int (*)(u32 *v, u32 min, u32 max, int wrap, int pad))
#define ui_sprite_update  GAME_FN(ADDR_ui_sprite_update, void (*)(void *))
#define sprite_command    GAME_FN(ADDR_sprite_palette, void (*)(void *sprite, int command))
#define ui_sound          GAME_FN(ADDR_ui_sound, void (*)(int))
#define layer_fill        GAME_FN(ADDR_layer_fill, void (*)(int layer, int x, int y, int w, int h, int entry))
#define text_layer        GAME_FN(ADDR_text_layer, void (*)(int control))
#define text_font         GAME_FN(ADDR_text_font, void (*)(int font, int colour, int bg))
#define text_draw         GAME_FN(ADDR_text_draw, int (*)(int tiles, int x, int y, const char *s, int align))

#define player_sex        GAME_VAR(ADDR_player_look, u8)          /* 0 male, 1 female */
#define screen            GAME_VAR(ADDR_screen_index, u32)
#define cab(n, field)     GAME_VAR(ADDR_screen_block + (n) * 0x8C + (field), u32)
#define CAB_MODE          0x74           /* 0 = a new Sim (every row works) */
#define CAB_ROW           0x78           /* the selected row, 0-4; ours is 5 */
#define CAB_STATE         0x84           /* 4 = CHOOSE: the turntable changes the row's value */

#define LIKES_ROW   5
#define ROW_Y       152                  /* the game's rows: y 32, 56 .. 128 */
#define ROW_TILE    19                   /* the new box: map rows 19-21 */
#define TILES       0x210                /* free text tiles (the game's rows end below 0x1C1) */

enum { AUTO, BOYS, GIRLS, ALL, NONE };
static const char *const names[] = { "", "Like Boys", "Like Girls", "Like All", "Like None" };

/* 'ROMA', then the state (tests find it with the magic). */
struct {
    u32 magic;
    u8 like, new_game, pad[2];           /* like: AUTO until chosen */
    u32 asked, allowed, bonus, draws;    /* chat checks, checks that said yes, bonus points, row draws */
} any_romance = { 0x414D4F52 };

static int effective(void)
{
    return any_romance.like ? any_romance.like : player_sex ? BOYS : GIRLS;
}

static int likes(int sex)
{
    int l = effective();
    return l == ALL || (l == BOYS && sex == 0) || (l == GIRLS && sex == 1);
}

/* ---- chats ------------------------------------------------------------------------------------------------
   Both game calls compare npc_sex(person) with the player's sex: "the same: no Flirt / Kiss" (and no extra
   relationship point). So: answer with the player's own sex for no, and with neither sex for yes. */
int ar_flirt_sex(int person)
{
    any_romance.asked++;
    if (!likes(npc_sex(person)))
        return player_sex;
    any_romance.allowed++;
    return 0xFF;
}

int ar_bonus_sex(int person)
{
    if (!likes(npc_sex(person)))
        return player_sex;
    any_romance.bonus++;
    return 0xFF;
}

/* ---- Create-a-Bod ------------------------------------------------------------------------------------------ */

static int same_row(const volatile u16 *map, int a, int b)
{
    for (int x = 0; x < 32; x++)
        if (map[a * 32 + x] != map[b * 32 + x])
            return 0;
    return 1;
}

/* A 6th box on the panel: the Hair Color box's tiles again, one row (3 tiles) lower. The game's mirrored panel
   for a female Sim is mirrored from the same map, so whole map rows work for both. */
static void draw_box(u32 n)
{
    u16 control = GAME_VAR(ADDR_cab_panel_layer, u16);
    volatile u16 *map = (volatile u16 *)(0x06000000 + n * 0x200000 + ((control >> 8) & 31) * 0x800);
    if (!same_row(map, 16, 13) || same_row(map, 19, 16))     /* the panel isn't there, or has our box already */
        return;
    for (int x = 0; x < 32; x++) {
        map[21 * 32 + x] = map[18 * 32 + x];                 /* the last box's bottom edge moves down */
        map[18 * 32 + x] = map[15 * 32 + x];                 /* the edge between two boxes */
        map[19 * 32 + x] = map[16 * 32 + x];
        map[20 * 32 + x] = map[17 * 32 + x];
    }
}

static void draw_row(u32 n)
{
    int female = player_sex;
    draw_box(n);
    layer_fill(0, female ? 16 : 0, ROW_TILE, 16, 2, 0);
    text_layer(GAME_VAR(ADDR_cab_text_layer, u16));
    text_font(7, cab(n, CAB_STATE) == 4 && cab(n, CAB_ROW) == LIKES_ROW ? 0x26 : 0x20, 0);
    text_draw(TILES, female ? 189 : 66, ROW_Y, names[effective()], 1);
    any_romance.draws++;
}

/* The game draws a row (all its calls come here): ours goes with it. */
void ar_cab_row(int row)
{
    u32 n = screen;
    int new_sim = cab(n, CAB_MODE) == 0;
    if (new_sim)
        draw_row(n);
    if (!(new_sim && row == LIKES_ROW && cab(n, CAB_ROW) == LIKES_ROW))
        cab_draw_row(row);                /* its "row 5" is the title: not when it means our selected row */
}

/* The lit box's sprite while it is on our row: the game places it by row (0-4), we move it one further down. */
void ar_cursor_update(u8 *s)
{
    ui_sprite_update(s);
    if (cab(screen, CAB_ROW) == LIKES_ROW) {
        *(volatile s32 *)(s + 0x1C) = (ROW_Y + 1) << 16;
        *(volatile s32 *)(s + 0x3C) = (ROW_Y + 1) << 16;
    }
}

static void select_row(u32 n, int row)
{
    u8 *s = (u8 *)GAME_VAR(ADDR_chat_sprites + n * 0x50, u32);
    cab(n, CAB_ROW) = row;
    if (s) {
        *(volatile u16 *)(s + 8) = (player_sex ? 5 : 0) + (row == LIKES_ROW ? 4 : row);
        *(void (**)(u8 *))(s + 0x4C) = row == LIKES_ROW ? ar_cursor_update : (void (*)(u8 *))ADDR_ui_sprite_update;
        sprite_command(s, 0x3B);          /* "go to your place" */
    }
    ui_sound(0);
}

/* Up / Down / Left / Right / the turntable on Create-a-Bod (the game's one call comes here). */
void ar_cab_input(void)
{
    u32 n = screen, row = cab(n, CAB_ROW);
    u16 pressed = GAME_VAR(ADDR_input_state + 10, u16), wheel = GAME_VAR(ADDR_cab_wheel_keys, u16);
    int values = cab(n, CAB_STATE) == 4 || (pressed & (KEY_LEFT | KEY_RIGHT));   /* as the game decides */

    if (cab(n, CAB_MODE) != 0) {
        cab_input();
    } else if (row == LIKES_ROW) {
        if (values) {
            u32 v = effective() - BOYS, was = v;
            key_step(&v, 0, NONE - BOYS, 1, wheel);
            pad_step(&v, 0, NONE - BOYS, 1, GAME_VAR(ADDR_input_state + 4, u16));
            if (v != was) {
                any_romance.like = BOYS + v;
                draw_row(n);
                ui_sound(0);
            }
        } else if ((wheel | pressed) & KEY_UP) {
            select_row(n, 4);
        }
    } else if (!values && row == 4 && ((wheel | pressed) & KEY_DOWN)) {
        select_row(n, LIKES_ROW);
    } else {
        cab_input();
    }
}

/* Create-a-Bod starts a new Sim (it copies the default look): the choice starts over. */
void *ar_new_look(void *dst, const void *src, unsigned len)
{
    any_romance.like = AUTO;
    return game_copy(dst, src, len);
}

/* The city is being set up for a new game: the load event that follows must keep Create-a-Bod's choice. */
u32 ar_new_game(u32 a, u32 b, u32 c, u32 d)
{
    any_romance.new_game = 1;
    return new_game_init(a, b, c, d);
}

/* ---- the Mods page, the save ------------------------------------------------------------------------------- */

static char *put(char *d, const char *s)
{
    while ((*d = *s++))
        d++;
    return d;
}

void mod_on_page(mod_page_t *p)
{
    /* the pictures (ui_sprite_table rows): two townspeople's faces, the heart box, the X-shaped frame */
    static const u16 icons[4] = { 511, 516, 356, 19 };
    /* The spaces around "Boys" matter: the core's selection frame has an empty label which the game draws with
       the tiles that then hold this first label, so what is in its first tile column shows up under the selected
       picture. Spaces keep that column blank. */
    static const char *const labels[4] = { "   Boys   ", "Girls", "All", "None" };
    if (p->tapped >= 0)
        any_romance.like = BOYS + p->tapped;
    if (p->keys_down & KEY_R)
        any_romance.like = BOYS + (effective() - BOYS + 1) % 4;
    if (p->keys_down & KEY_L)
        any_romance.like = BOYS + (effective() - BOYS + 3) % 4;
    char line[32];
    put(put(line, names[effective()]), any_romance.like ? "" : " (default)");
    p->print(p, line);
    p->selected = effective() - BOYS;
    for (int i = 0; i < 4; i++)
        p->icon(p, icons[i], 40 + 46 * i, 80, labels[i]);
}

int mod_on_save(u8 *buf, int max)
{
    if (max < 1)
        return -1;
    buf[0] = any_romance.like;
    return 1;
}

void mod_on_load(const u8 *buf, int len)
{
    if (buf && len >= 1)
        any_romance.like = buf[0] <= NONE ? buf[0] : AUTO;
    else if (!any_romance.new_game)
        any_romance.like = AUTO;
    any_romance.new_game = 0;
}
