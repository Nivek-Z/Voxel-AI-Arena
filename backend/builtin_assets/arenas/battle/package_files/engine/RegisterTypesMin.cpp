
#include <Jolt/Jolt.h>
#include <Jolt/RegisterTypes.h>
#include <Jolt/Core/Factory.h>
#include <Jolt/Core/RTTI.h>
#include <Jolt/Physics/Collision/CollisionDispatch.h>
#include <Jolt/Physics/Collision/Shape/SphereShape.h>
#include <Jolt/Physics/Collision/Shape/BoxShape.h>
#include <Jolt/Physics/Collision/Shape/CylinderShape.h>
#include <Jolt/Physics/Collision/Shape/ConvexHullShape.h>
#include <Jolt/Physics/Collision/Shape/OffsetCenterOfMassShape.h>
#include <Jolt/Physics/Collision/Shape/StaticCompoundShape.h>
#include <Jolt/Physics/Collision/Shape/CompoundShape.h>
#include <Jolt/Physics/Collision/Shape/ConvexShape.h>
#include <Jolt/Physics/Collision/PhysicsMaterialSimple.h>
#include <Jolt/Physics/Body/BodyCreationSettings.h>

JPH_DECLARE_RTTI_WITH_NAMESPACE_FOR_FACTORY(JPH_EXPORT, JPH, PhysicsMaterial)
JPH_DECLARE_RTTI_WITH_NAMESPACE_FOR_FACTORY(JPH_EXPORT, JPH, GroupFilter)
JPH_DECLARE_RTTI_WITH_NAMESPACE_FOR_FACTORY(JPH_EXPORT, JPH, GroupFilterTable)
JPH_DECLARE_RTTI_WITH_NAMESPACE_FOR_FACTORY(JPH_EXPORT, JPH, BodyCreationSettings)

JPH_NAMESPACE_BEGIN
bool VerifyJoltVersionIDInternal(uint64 inVersionID) { return inVersionID == JPH_VERSION_ID; }
void RegisterTypesInternal(uint64 inVersionID) {
    if (!VerifyJoltVersionIDInternal(inVersionID)) std::abort();
    CollisionDispatch::sInit();
    CompoundShape::sRegister();
    ConvexShape::sRegister();
    StaticCompoundShape::sRegister();
    SphereShape::sRegister();
    BoxShape::sRegister();
    CylinderShape::sRegister();
    ConvexHullShape::sRegister();
    OffsetCenterOfMassShape::sRegister();
    const RTTI *types[] = {
        JPH_RTTI(CompoundShapeSettings),
        JPH_RTTI(StaticCompoundShapeSettings),
        JPH_RTTI(SphereShapeSettings),
        JPH_RTTI(BoxShapeSettings),
        JPH_RTTI(CylinderShapeSettings),
        JPH_RTTI(ConvexHullShapeSettings),
        JPH_RTTI(OffsetCenterOfMassShapeSettings),
        JPH_RTTI(PhysicsMaterial),
        JPH_RTTI(PhysicsMaterialSimple),
        JPH_RTTI(GroupFilter),
        JPH_RTTI(GroupFilterTable),
        JPH_RTTI(BodyCreationSettings),
    };
    Factory::sInstance->Register(types, (uint)std::size(types));
    if (PhysicsMaterial::sDefault == nullptr)
        PhysicsMaterial::sDefault = new PhysicsMaterialSimple("Default", Color::sGrey);
}
void UnregisterTypes() {
    if (Factory::sInstance != nullptr) Factory::sInstance->Clear();
    PhysicsMaterial::sDefault = nullptr;
}
JPH_NAMESPACE_END
