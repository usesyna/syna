/** The people of the workspace as choices: a name two of them share comes with the email. */
export function choicesOf(
  members: { user_id: string; name: string; email: string }[] | undefined,
  me: { user: { id: string; name: string; email: string } } | null | undefined,
) {
  const people =
    members?.map((member) => ({
      value: member.user_id,
      label: member.name,
      email: member.email,
    })) ?? (me ? [{ value: me.user.id, label: me.user.name, email: me.user.email }] : [])
  const named = new Map<string, number>()
  for (const person of people) named.set(person.label, (named.get(person.label) ?? 0) + 1)
  return people.map((person) =>
    (named.get(person.label) ?? 0) > 1
      ? { ...person, label: `${person.label} (${person.email})` }
      : person,
  )
}
