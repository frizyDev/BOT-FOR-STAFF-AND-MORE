import os, sqlite3, time, datetime as dt
import discord
from discord import app_commands
from dotenv import load_dotenv

load_dotenv()
db = sqlite3.connect("staff.db")
db.executescript("""
CREATE TABLE IF NOT EXISTS conf(guild INTEGER, k TEXT, v INTEGER, PRIMARY KEY(guild,k));
CREATE TABLE IF NOT EXISTS roles(role INTEGER PRIMARY KEY, guild INTEGER);
CREATE TABLE IF NOT EXISTS sanz(id INTEGER PRIMARY KEY, guild INTEGER, user INTEGER, mod INTEGER,
 tipo TEXT, motivo TEXT, ts INTEGER, attiva INTEGER DEFAULT 1);
""")

def get(g, k):
    r = db.execute("SELECT v FROM conf WHERE guild=? AND k=?", (g, k)).fetchone()
    return r[0] if r else None

def put(g, k, v):
    with db: db.execute("INSERT OR REPLACE INTO conf VALUES(?,?,?)", (g, k, v))

def staff_roles(guild):
    ids = [r[0] for r in db.execute("SELECT role FROM roles WHERE guild=?", (guild.id,))]
    return sorted(filter(None, map(guild.get_role, ids)), reverse=True)

def top_staff(m):
    return next((r for r in staff_roles(m.guild) if r in m.roles), None)

class Bot(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True
        super().__init__(intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self.tree = app_commands.CommandTree(self)
    async def setup_hook(self):
        await self.tree.sync()
    async def on_ready(self):
        for g in self.guilds:
            for m in g.members: await nick(m)
            await lista(g)
    async def on_member_update(self, before, after):
        if before.roles != after.roles or before.display_name != after.display_name:
            await nick(after)
            await lista(after.guild)
    async def on_member_remove(self, m):
        await lista(m.guild)

bot = Bot()

async def nick(m):
    """Mantiene 'Nome | Ruolo' per lo staff."""
    if m.bot: return
    base, sep, tail = m.display_name.rpartition(" | ")
    ours = sep and any(r.name[:20] == tail for r in staff_roles(m.guild))
    if not ours: base = m.display_name
    role = top_staff(m)
    suffix = f" | {role.name[:20]}" if role else ""
    new = base[:32 - len(suffix)] + suffix
    if new != m.display_name and (role or ours):
        try: await m.edit(nick=new)
        except discord.HTTPException: pass   # proprietario o ruolo sopra il bot

async def lista(g):
    channel = g.get_channel(get(g.id, "lista") or 0)
    if not channel: return
    roles, blocks = staff_roles(g), []
    for r in roles:
        people = [m.mention for m in r.members if top_staff(m) == r]
        blocks.append(f"**{r.mention}** ({len(people)})\n" + ("\n".join(people) or "—"))
    embed = discord.Embed(title="📋 Lista staff", description="\n\n".join(blocks)[:4096] or "Nessun ruolo staff.")
    try:
        mid = get(g.id, "msg")
        if mid:
            try: return await channel.get_partial_message(mid).edit(embed=embed)
            except discord.NotFound: pass
        put(g.id, "msg", (await channel.send(embed=embed)).id)
    except discord.HTTPException as e:
        print("Lista staff non aggiornata:", e)

async def no(i, text):
    await i.response.send_message("⛔ " + text, ephemeral=True)

async def check(i, target):
    """Solo staff, e solo verso chi sta più in basso."""
    a, g = i.user, i.guild
    if a.id != g.owner_id:
        if not top_staff(a): return await no(i, "Comando riservato allo staff.")
        if target == a or target.id == g.owner_id or target.top_role >= a.top_role:
            return await no(i, "Puoi agire solo su chi è sotto di te.")
    elif target == a: return await no(i, "Non puoi agire su te stesso.")
    return True

async def log(i, user, tipo, motivo):
    with db:
        n = db.execute("INSERT INTO sanz(guild,user,mod,tipo,motivo,ts) VALUES(?,?,?,?,?,?)",
            (i.guild_id, user.id, i.user.id, tipo, motivo, int(time.time()))).lastrowid
    e = discord.Embed(title=f"Sanzione #{n}: {tipo}", color=0xE74C3C,
        description=f"Utente: {user.mention}\nDa: {i.user.mention}\nMotivo: {motivo}")
    ch = i.guild.get_channel(get(i.guild_id, "log") or 0)
    if ch:
        try: await ch.send(embed=e)
        except discord.HTTPException: pass
    try: await user.send(f"Hai ricevuto: {tipo} in {i.guild.name}. Motivo: {motivo}")
    except discord.HTTPException: pass
    await i.followup.send(embed=e, ephemeral=True)

def opts(*names): return [app_commands.Choice(name=n, value=n) for n in names]
Motivo = app_commands.Range[str, 1, 500]

@bot.tree.command(description="Imposta i canali della lista staff e dei log")
@app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
async def configura(i: discord.Interaction, canale_lista: discord.TextChannel, canale_log: discord.TextChannel):
    put(i.guild_id, "lista", canale_lista.id); put(i.guild_id, "log", canale_log.id); put(i.guild_id, "msg", 0)
    await i.response.send_message("✅ Canali salvati.", ephemeral=True)
    await lista(i.guild)

@bot.tree.command(name="ruolo-staff", description="Segna o togli un ruolo come ruolo staff")
@app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
async def ruolo_staff(i: discord.Interaction, ruolo: discord.Role, attivo: bool):
    if ruolo.is_default() or ruolo.managed: return await no(i, "Ruolo non valido.")
    with db:
        if attivo: db.execute("INSERT OR REPLACE INTO roles VALUES(?,?)", (ruolo.id, i.guild_id))
        else: db.execute("DELETE FROM roles WHERE role=?", (ruolo.id,))
    await i.response.send_message("✅ Salvato.", ephemeral=True)
    for m in ruolo.members: await nick(m)
    await lista(i.guild)

async def gestisci(i, utente, ruolo, add):
    if not await check(i, utente): return
    if ruolo.is_default() or not ruolo.is_assignable():
        return await no(i, "Il bot non può gestire quel ruolo (deve stare sotto il suo).")
    p = ruolo.permissions
    risky = any((p.administrator, p.manage_guild, p.manage_roles, p.manage_channels,
                 p.manage_webhooks, p.ban_members, p.kick_members, p.mention_everyone))
    if i.user.id != i.guild.owner_id and (ruolo >= i.user.top_role or
            (risky and not i.user.guild_permissions.administrator)):
        return await no(i, "Quel ruolo è pari o superiore al tuo, o ha permessi delicati.")
    await i.response.defer(ephemeral=True)
    fn = utente.add_roles if add else utente.remove_roles
    await fn(ruolo, reason=f"Richiesto da {i.user}")
    await i.followup.send(f"✅ {ruolo.mention} {'aggiunto a' if add else 'rimosso da'} {utente.mention}", ephemeral=True)
    ch = i.guild.get_channel(get(i.guild_id, "log") or 0)
    if ch:
        await ch.send(f"🔧 {i.user.mention} ha {'aggiunto' if add else 'rimosso'} {ruolo.mention} a {utente.mention}")

@bot.tree.command(name="aggiungi-ruoli", description="Aggiungi un ruolo a un utente")
@app_commands.guild_only()
async def aggiungi(i: discord.Interaction, utente: discord.Member, ruolo: discord.Role):
    await gestisci(i, utente, ruolo, True)

@bot.tree.command(name="rimuovi-ruoli", description="Rimuovi un ruolo a un utente")
@app_commands.guild_only()
async def rimuovi(i: discord.Interaction, utente: discord.Member, ruolo: discord.Role):
    await gestisci(i, utente, ruolo, False)

@bot.tree.command(description="Sanziona un utente")
@app_commands.choices(tipo=opts("warn", "timeout", "kick", "ban"))
@app_commands.guild_only()
async def sanziona(i: discord.Interaction, utente: discord.Member, tipo: app_commands.Choice[str],
                   motivo: Motivo, minuti: app_commands.Range[int, 1, 40320] = 60):
    if not await check(i, utente): return
    if top_staff(utente): return await no(i, "È dello staff: usa /sanziona-staff.")
    t, perm = tipo.value, i.user.guild_permissions
    if (t == "kick" and not perm.kick_members) or (t == "ban" and not perm.ban_members):
        return await no(i, f"Per il {t} serve il relativo permesso Discord.")
    await i.response.defer(ephemeral=True)
    try:
        if t == "timeout": await utente.timeout(dt.timedelta(minutes=minuti), reason=motivo)
        elif t == "kick": await utente.kick(reason=motivo)
        elif t == "ban": await utente.ban(reason=motivo)
    except discord.HTTPException:
        return await i.followup.send("⛔ Il bot non ha i permessi per farlo.", ephemeral=True)
    await log(i, utente, t, motivo)

@bot.tree.command(name="sanziona-staff", description="Sanziona un membro dello staff")
@app_commands.choices(tipo=opts("richiamo", "degrado", "rimozione dallo staff"))
@app_commands.guild_only()
async def sanziona_staff(i: discord.Interaction, utente: discord.Member,
                         tipo: app_commands.Choice[str], motivo: Motivo):
    if not await check(i, utente): return
    mine = [r for r in staff_roles(i.guild) if r in utente.roles]
    if not mine: return await no(i, "Non fa parte dello staff.")
    await i.response.defer(ephemeral=True)
    t = tipo.value
    try:
        if t == "degrado":   # toglie il grado più alto e assegna quello subito sotto
            lower = [r for r in staff_roles(i.guild) if r < mine[0]]
            if lower: await utente.add_roles(lower[0], reason=motivo)
            await utente.remove_roles(mine[0], reason=motivo)
        elif t != "richiamo":
            await utente.remove_roles(*mine, reason=motivo)
    except discord.HTTPException:
        return await i.followup.send("⛔ Il bot non può modificare quei ruoli.", ephemeral=True)
    await log(i, utente, f"staff: {t}", motivo)

@bot.tree.command(description="Storico sanzioni di un utente")
@app_commands.guild_only()
async def storico(i: discord.Interaction, utente: discord.User):
    if not (top_staff(i.user) or i.user.id == i.guild.owner_id): return await no(i, "Solo staff.")
    rows = db.execute("SELECT id,tipo,motivo,mod,ts,attiva FROM sanz WHERE guild=? AND user=? "
                      "ORDER BY id DESC LIMIT 15", (i.guild_id, utente.id)).fetchall()
    text = "\n".join(f"{'' if a else '~~'}#{n} {t} · <t:{ts}:d> · <@{m}>: {why[:100]}{'' if a else '~~'}"
                     for n, t, why, m, ts, a in rows)
    await i.response.send_message(embed=discord.Embed(title=f"Storico di {utente}",
        description=text[:4096] or "Nessuna sanzione."), ephemeral=True)

@bot.tree.command(name="annulla-sanzione", description="Annulla una sanzione nello storico")
@app_commands.guild_only()
async def annulla(i: discord.Interaction, numero: int):
    r = db.execute("SELECT user,mod FROM sanz WHERE id=? AND guild=?", (numero, i.guild_id)).fetchone()
    if not r: return await no(i, "Sanzione non trovata.")
    ok = i.user.id == i.guild.owner_id or (top_staff(i.user) and i.user.id != r[0]
         and (i.user.id == r[1] or i.user.guild_permissions.administrator))
    if not ok: return await no(i, "Può annullarla chi l'ha data o un amministratore.")
    with db: db.execute("UPDATE sanz SET attiva=0 WHERE id=?", (numero,))
    await i.response.send_message(f"✅ #{numero} annullata nello storico.", ephemeral=True)
#include "DiscordLocalPlayerSubsystem.h"

void UpdatePresence(UDiscordClient* Client)
{
    UDiscordActivity* Activity = NewObject<UDiscordActivity>();
    Activity->Init();
    Activity->SetType(EDiscordActivityTypes::Watching);
    Activity->SetDetails(TEXT("implode"));
    Activity->SetState(TEXT("senza stato mentale"));

    UDiscordActivityAssets* Assets = NewObject<UDiscordActivityAssets>();
    Assets->Init();
    Assets->SetLargeImage(TEXT("https://i.pinimg.com/736x/2c/cb/aa/2ccbaa09becf9a3560e9d47fecf8e83d.jpg"));
    Assets->SetLargeText(TEXT("marine"));
    Assets->SetSmallImage(TEXT("https://i.pinimg.com/736x/96/31/a1/9631a1705608453df636794cd70b5f72.jpg"));
    Assets->SetSmallText(TEXT("Level 999"));
    Activity->SetAssets(Assets);

    UDiscordActivityButton* Button1 = NewObject<UDiscordActivityButton>();
    Button1->Init();
    Button1->SetLabel(TEXT("entra nel server"));
    Button1->SetUrl(TEXT("https://discord.gg/Ew4Q9Yw5J4"));
    Activity->AddButton(Button1);

    Client->UpdateRichPresence(Activity,
        FDiscordClientUpdateRichPresenceCallback::CreateLambda([](UDiscordClientResult* Result) {
            if (!Result->Successful()) {
                UE_LOG(LogTemp, Error, TEXT("Failed to update Rich Presence"));
            }
        }));
}

if __name__ == "__main__":
    bot.run(os.environ["DISCORD_TOKEN"])
