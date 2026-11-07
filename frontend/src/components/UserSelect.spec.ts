/**
 * UserSelect org-first contract.
 *
 * Covers the current requirement: pick org first, then member; when only a
 * college is chosen the member list is limited to that college's admin
 * (role_code=COLLEGE_ADMIN) and that filter is opt-in via `collegeRoleCode`.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import ElementPlus, { ElSelect } from 'element-plus'
import UserSelect from '@/components/UserSelect.vue'

const mocks = vi.hoisted(() => ({
  listColleges: vi.fn(async () => [
    { id: 10, parent_id: null, name: 'CollegeA', code: 'C-A', type: 'COLLEGE', status: 1 },
  ]),
  listRooms: vi.fn(async () => [
    { id: 20, parent_id: 10, name: 'RoomA', code: 'R-A', type: 'ROOM', status: 1 },
  ]),
  fetchUsersPage: vi.fn(async (_params: Record<string, unknown> = {}) => ({
    items: [
      {
        id: 5,
        username: 'ca',
        employee_no: 'E5',
        real_name: 'CollegeAdminA',
        college_id: 10,
        department_id: null,
        roles: [{ id: 3, code: 'COLLEGE_ADMIN', name: 'college admin' }],
        status: 1,
      },
    ],
    total: 1,
  })),
  getUser: vi.fn(async (id: number) => ({
    id,
    username: id === 9 ? 'me' : 'ca',
    employee_no: id === 9 ? 'E9' : 'E5',
    real_name: id === 9 ? '我自己' : 'CollegeAdminA',
    college_id: 10,
    department_id: null,
    status: 1,
  })),
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    profile: { id: 9, collegeId: null, departmentId: null },
    hasPermission: () => true,
  }),
}))

vi.mock('@/api/organization', () => ({
  listColleges: mocks.listColleges,
  listRooms: mocks.listRooms,
  fetchUsersPage: mocks.fetchUsersPage,
  getUser: mocks.getUser,
}))

/** Minimal structural view of the Element Plus selects under test. */
interface SelectLike {
  vm: { $emit: (event: string, ...args: unknown[]) => void }
  props: (name: string) => unknown
}

function factory(props: Record<string, unknown>): VueWrapper {
  return mount(UserSelect, {
    props: { modelValue: null, orgFirst: true, ...props },
    global: { plugins: [ElementPlus] },
    attachTo: document.body,
  })
}

/** [college, room, member] selects. */
function selects(wrapper: VueWrapper): SelectLike[] {
  return wrapper.findAllComponents(ElSelect) as unknown as SelectLike[]
}

async function pickCollege(wrapper: VueWrapper, id = 10) {
  const college = selects(wrapper)[0]
  college.vm.$emit('update:modelValue', id)
  college.vm.$emit('change', id)
  await flushPromises()
}

function lastParams(): Record<string, unknown> {
  const calls = mocks.fetchUsersPage.mock.calls
  return calls[calls.length - 1]?.[0] ?? {}
}

beforeEach(() => {
  mocks.fetchUsersPage.mockClear()
  mocks.listRooms.mockClear()
})

describe('UserSelect org-first', () => {
  it('keeps the member select disabled until an org is chosen', async () => {
    const wrapper = factory({ collegeRoleCode: 'COLLEGE_ADMIN' })
    await flushPromises()
    expect(selects(wrapper)[2].props('disabled')).toBe(true)
    await pickCollege(wrapper)
    expect(selects(wrapper)[2].props('disabled')).toBe(false)
  })

  it('limits college-only members to COLLEGE_ADMIN when collegeRoleCode is set', async () => {
    const wrapper = factory({ collegeRoleCode: 'COLLEGE_ADMIN' })
    await flushPromises()
    await pickCollege(wrapper)
    selects(wrapper)[2].vm.$emit('visible-change', true)
    await flushPromises()
    expect(lastParams().college_id).toBe(10)
    expect(lastParams().role_code).toBe('COLLEGE_ADMIN')
  })

  it('does not send role_code when a room is also selected', async () => {
    const wrapper = factory({ collegeRoleCode: 'COLLEGE_ADMIN' })
    await flushPromises()
    await pickCollege(wrapper)
    const room = selects(wrapper)[1]
    room.vm.$emit('update:modelValue', 20)
    room.vm.$emit('change', 20)
    await flushPromises()
    selects(wrapper)[2].vm.$emit('visible-change', true)
    await flushPromises()
    expect(lastParams().department_id).toBe(20)
    expect(lastParams().role_code).toBeUndefined()
  })

  it('limits room members to DEPARTMENT_ADMIN when departmentRoleCode is set', async () => {
    const wrapper = factory({
      collegeRoleCode: 'COLLEGE_ADMIN',
      departmentRoleCode: 'DEPARTMENT_ADMIN',
    })
    await flushPromises()
    await pickCollege(wrapper)
    const room = selects(wrapper)[1]
    room.vm.$emit('update:modelValue', 20)
    room.vm.$emit('change', 20)
    await flushPromises()
    selects(wrapper)[2].vm.$emit('visible-change', true)
    await flushPromises()
    expect(lastParams().department_id).toBe(20)
    expect(lastParams().role_code).toBe('DEPARTMENT_ADMIN')
  })

  it('keeps college-only members unfiltered when collegeRoleCode is absent', async () => {
    const wrapper = factory({})
    await flushPromises()
    await pickCollege(wrapper)
    selects(wrapper)[2].vm.$emit('visible-change', true)
    await flushPromises()
    expect(lastParams().college_id).toBe(10)
    expect(lastParams().role_code).toBeUndefined()
  })

  // Phase 54：学院管理员手动上传时「负责人」候选必须包含本人
  it('adds the current user to the candidates when includeSelf is set', async () => {
    mocks.getUser.mockClear()
    const wrapper = factory({ includeSelf: true })
    await flushPromises()
    await pickCollege(wrapper)
    selects(wrapper)[2].vm.$emit('visible-change', true)
    await flushPromises()
    // 本人 id=9（auth.profile.id），后端列表只回了 id=5 → 必须补齐本人
    expect(mocks.getUser).toHaveBeenCalledWith(9)
  })

  it('does not fetch the current user when includeSelf is absent', async () => {
    mocks.getUser.mockClear()
    const wrapper = factory({})
    await flushPromises()
    await pickCollege(wrapper)
    selects(wrapper)[2].vm.$emit('visible-change', true)
    await flushPromises()
    expect(mocks.getUser).not.toHaveBeenCalled()
  })
})
